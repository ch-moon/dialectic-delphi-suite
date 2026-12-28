"""Cursor CLI (cursor-agent) provider for xAI Grok 4.7 with strict read-only & config isolation."""

from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from dsuite.core.isolation import (
    HarnessError,
    atomic_write_text,
    run_isolated_process,
    sandbox_dir,
    scrub_env,
)
from dsuite.core.profiles import assert_model_zdr
from dsuite.core.schemas import extract_json_payload, unwrap_cli_envelope, validate_payload
from dsuite.providers.base import (
    BuiltCommand,
    DetectionInfo,
    ProviderAdapter,
    ProviderCapabilities,
    ProviderRequest,
    ProviderResponse,
    is_windows_script_wrapper,
    probe_binary_version,
)

DEFAULT_CURSOR_MODEL = "grok-4.7-high"
CURSOR_BRIEF_THRESHOLD_CHARS = 8000

FORBIDDEN_CURSOR_FLAGS = frozenset(
    {
        "-f",
        "--force",
        "--yolo",
        "--approve-mcps",
    }
)

_VERSION_DIR_RE = re.compile(
    r"^(\d{4})\.(\d{1,2})\.(\d{1,2})(?:-(\d{2})-(\d{2})-(\d{2}))?-([a-f0-9]+)$"
)


def _version_dir_sort_key(path: Path) -> Tuple[int, int, int, int, int, int, float, str]:
    match = _VERSION_DIR_RE.match(path.name)
    if not match:
        return (0, 0, 0, 0, 0, 0, 0.0, path.name)
    year, month, day = int(match.group(1)), int(match.group(2)), int(match.group(3))
    hh = int(match.group(4) or 0)
    mm = int(match.group(5) or 0)
    ss = int(match.group(6) or 0)
    try:
        mtime = path.stat().st_mtime
    except OSError:
        mtime = 0.0
    return (year, month, day, hh, mm, ss, mtime, path.name)


def _is_within_dir(target: Path, parent: Path) -> bool:
    """Return True if ``target`` equals ``parent`` or is any descendant of ``parent``."""
    resolved_target = target.resolve()
    resolved_parent = parent.resolve()
    return resolved_target == resolved_parent or resolved_parent in resolved_target.parents


def resolve_cursor_binary() -> Tuple[List[str], Optional[str]]:
    """Locate the latest Cursor Agent version (``node.exe`` + ``index.js``) or PATH binary."""
    if os.name == "nt":
        local_appdata = os.environ.get("LOCALAPPDATA", "")
        if local_appdata:
            versions_dir = Path(local_appdata) / "cursor-agent" / "versions"
            if versions_dir.is_dir():
                valid_dirs: List[Path] = []
                for entry in versions_dir.iterdir():
                    if not entry.is_dir():
                        continue
                    if entry.name.endswith(".previous"):
                        continue
                    if not _VERSION_DIR_RE.match(entry.name):
                        continue
                    node_exe = entry / "node.exe"
                    index_js = entry / "index.js"
                    if node_exe.is_file() and index_js.is_file():
                        valid_dirs.append(entry)
                if valid_dirs:
                    valid_dirs.sort(key=_version_dir_sort_key, reverse=True)
                    best = valid_dirs[0]
                    cmd = [str(best / "node.exe"), str(best / "index.js")]
                    ver = probe_binary_version(cmd) or best.name
                    return cmd, ver
    else:
        versions_dir = Path.home() / ".local" / "share" / "cursor-agent" / "versions"
        if versions_dir.is_dir():
            valid_dirs = [
                entry
                for entry in versions_dir.iterdir()
                if entry.is_dir()
                and not entry.name.endswith(".previous")
                and _VERSION_DIR_RE.match(entry.name)
                and (entry / "node").is_file()
                and (entry / "index.js").is_file()
            ]
            if valid_dirs:
                valid_dirs.sort(key=_version_dir_sort_key, reverse=True)
                best = valid_dirs[0]
                cmd = [str(best / "node"), str(best / "index.js")]
                ver = probe_binary_version(cmd) or best.name
                return cmd, ver

    names = (
        ("cursor-agent.exe", "cursor-agent.cmd", "agent.exe", "agent.cmd", "cursor-agent", "agent")
        if os.name == "nt"
        else ("cursor-agent", "agent")
    )
    for exe_name in names:
        found = shutil.which(exe_name)
        if found and not is_windows_script_wrapper(found):
            ver = probe_binary_version([found])
            return [found], ver

    raise HarnessError(
        "Cursor CLI (cursor-agent) not found in %LOCALAPPDATA%\\cursor-agent\\versions or PATH."
    )


class CursorCLIProvider(ProviderAdapter):
    """Clean-room adapter for Cursor CLI (Pool 4: X Premium / Grok 4.7).

    Security guarantees:
    - Always runs with ``--mode ask`` (read-only) and ``--trust`` on an empty temp workspace.
    - Uses ``--sandbox disabled`` on Windows and ``--sandbox enabled`` on Unix.
    - Always isolates ``CURSOR_CONFIG_DIR`` into a temporary directory (rejecting ``~/.cursor``
      and any child path BEFORE directory creation) so personal settings and chat history
      are NEVER mutated.
    - Strictly forbids ``-f``, ``--force``, ``--yolo``, ``--approve-mcps``.
    - Hard-blocks ``no_zdr`` models (e.g. ``claude-fable-5-2-*``) unless ``allow_no_zdr=True``.
    """

    name = "cursor"
    default_model = DEFAULT_CURSOR_MODEL
    capabilities = ProviderCapabilities(
        tier="frontier",
        family="xai",
        supports_json_schema=False,
        supports_read_paths=False,
        supports_stdin=False,
        supports_effort=False,
        supports_verbosity=False,
        zdr_default=False,
    )

    def __init__(
        self,
        *,
        binary_cmd: Optional[Sequence[str]] = None,
        default_model: str = DEFAULT_CURSOR_MODEL,
    ) -> None:
        self._explicit_cmd = [str(p) for p in binary_cmd] if binary_cmd else None
        self.default_model = default_model
        self._cached_resolution: Optional[Tuple[List[str], Optional[str]]] = None

    def resolve_command(self) -> Tuple[List[str], Optional[str]]:
        if self._explicit_cmd:
            ver = probe_binary_version(self._explicit_cmd)
            return list(self._explicit_cmd), ver
        if self._cached_resolution is None:
            self._cached_resolution = resolve_cursor_binary()
        cmd, ver = self._cached_resolution
        return list(cmd), ver

    def detect(self) -> DetectionInfo:
        try:
            cmd, ver = self.resolve_command()
            sandbox_mode = "disabled" if os.name == "nt" else "enabled"
            return DetectionInfo(
                provider=self.name,
                available=True,
                binary_path=cmd[0],
                command=tuple(cmd),
                version=ver,
                tier=self.capabilities.tier,
                family=self.capabilities.family,
                details={
                    "default_model": self.default_model,
                    "mode": "ask",
                    "sandbox": sandbox_mode,
                    "config_isolation": "CURSOR_CONFIG_DIR=<temp>",
                    "forbidden_flags": sorted(FORBIDDEN_CURSOR_FLAGS),
                },
            )
        except HarnessError as exc:
            return DetectionInfo(
                provider=self.name,
                available=False,
                binary_path=None,
                command=(),
                version=None,
                tier=self.capabilities.tier,
                family=self.capabilities.family,
                error=str(exc),
            )

    def _build_smoke_request(self, *, timeout_sec: int = 90) -> ProviderRequest:
        return ProviderRequest(
            prompt="Reply with exactly OK.",
            model="grok-4.7-low",
            timeout_sec=timeout_sec,
        )

    def build_command(
        self,
        request: ProviderRequest,
        iso_dir: Path,
        *,
        config_dir: Optional[Path] = None,
        binary_cmd: Optional[Sequence[str]] = None,
        platform_name: Optional[str] = None,
        require_binary: bool = False,
    ) -> BuiltCommand:
        target_model = request.model or self.default_model
        assert_model_zdr(target_model, allow_no_zdr=request.allow_no_zdr)

        if binary_cmd is not None:
            base_cmd = [str(p) for p in binary_cmd]
        else:
            try:
                base_cmd, _ = self.resolve_command()
            except HarnessError:
                if require_binary:
                    raise
                base_cmd = ["cursor-agent"]

        iso_path = Path(iso_dir)
        cfg_path = (
            Path(config_dir)
            if config_dir is not None
            else (iso_path.parent / f"{iso_path.name}_cursor_cfg")
        )

        # Validate config_dir BEFORE mkdir() so ~/.cursor or any child path is never touched
        user_cursor_dir = Path.home() / ".cursor"
        if _is_within_dir(cfg_path, user_cursor_dir):
            raise HarnessError(
                "CURSOR_CONFIG_DIR must be isolated and must NEVER point to ~/.cursor or a child directory."
            )

        iso_path.mkdir(parents=True, exist_ok=True)
        cfg_path.mkdir(parents=True, exist_ok=True)

        effective_os = platform_name or os.name
        sandbox_mode = "disabled" if effective_os == "nt" else "enabled"

        full_prompt = request.prompt
        if request.system_prompt:
            full_prompt = (
                f"[SYSTEM DIRECTIVE]\n{request.system_prompt}\n\n[TASK]\n{request.prompt}"
            )

        if request.schema is not None:
            clean_schema = {k: v for k, v in request.schema.items() if k != "$schema"}
            schema_json = json.dumps(clean_schema, ensure_ascii=False, indent=2, allow_nan=False)
            full_prompt = (
                f"{full_prompt}\n\n"
                "[STRICT JSON OUTPUT CONTRACT]\n"
                "Respond ONLY with a single valid JSON object conforming strictly to this JSON Schema "
                "(no prose before or after the JSON object):\n"
                f"```json\n{schema_json}\n```"
            )

        brief_path: Optional[Path] = None
        if len(full_prompt) > CURSOR_BRIEF_THRESHOLD_CHARS:
            brief_path = iso_path / "brief.md"
            atomic_write_text(brief_path, full_prompt)
            prompt_arg = (
                f"Read '{brief_path.name}' in the workspace directory and follow all instructions "
                "inside it verbatim. Do not mention the wrapper file."
            )
        else:
            prompt_arg = full_prompt
            if prompt_arg.startswith("-"):
                prompt_arg = "Evaluate the following:\n" + prompt_arg

        cmd: List[str] = [
            *base_cmd,
            "-p",
            prompt_arg,
            "--mode",
            "ask",
            "--sandbox",
            sandbox_mode,
            "--trust",
            "--workspace",
            str(iso_path),
            "--output-format",
            "json",
            "--model",
            target_model,
        ]

        violating = [flag for flag in cmd if flag in FORBIDDEN_CURSOR_FLAGS]
        if violating:
            raise HarnessError(f"Forbidden Cursor CLI flags detected: {violating}")

        extra_env: Dict[str, str] = {"CURSOR_CONFIG_DIR": str(cfg_path)}
        local_appdata = os.environ.get("LOCALAPPDATA", "")
        if local_appdata and not os.environ.get("NODE_COMPILE_CACHE"):
            extra_env["NODE_COMPILE_CACHE"] = str(Path(local_appdata) / "cursor-compile-cache")

        env = scrub_env(extra_set=extra_env)
        return BuiltCommand(
            cmd=cmd,
            env=env,
            stdin_text=None,
            brief_file=brief_path,
            config_dir=cfg_path,
        )

    def invoke(self, request: ProviderRequest) -> ProviderResponse:
        target_model, clean_prompt, clean_sys, clean_schema, redacted_count = self._preflight(request)
        effective_req = ProviderRequest(
            prompt=clean_prompt,
            system_prompt=clean_sys,
            model=target_model,
            effort=request.effort,
            verbosity=request.verbosity,
            schema=clean_schema,
            timeout_sec=request.timeout_sec,
            read_paths=request.read_paths,
            allow_no_zdr=request.allow_no_zdr,
            allow_failover=request.allow_failover,
            redact_secrets=request.redact_secrets,
            skip_sanitizer=True,
            allow_recursive=request.allow_recursive,
            extra_metadata=request.extra_metadata,
        )

        with sandbox_dir("dsuite_cursor_ws_") as iso_ws, tempfile.TemporaryDirectory(
            prefix="dsuite_cursor_cfg_", ignore_cleanup_errors=True
        ) as cfg_tmp:
            cfg_dir = Path(cfg_tmp)
            built = self.build_command(
                effective_req,
                iso_ws,
                config_dir=cfg_dir,
                require_binary=True,
            )
            proc = run_isolated_process(
                built.cmd,
                cwd=iso_ws,
                env=built.env,
                stdin_text=None,
                timeout_sec=effective_req.timeout_sec,
                label="Cursor CLI",
                allow_recursive=effective_req.allow_recursive,
            )

        if proc.timed_out:
            raise HarnessError(
                f"Cursor CLI timed out after {effective_req.timeout_sec}s "
                f"(model={target_model}). stderr={proc.stderr[-500:]}"
            )

        extracted_text, meta = unwrap_cli_envelope(proc.stdout)
        observed_model = str(meta.get("observed_model") or "") or "(requested)"

        if meta.get("is_error"):
            raise HarnessError(
                f"Cursor CLI reported error (exit {proc.returncode}, model={target_model}): "
                f"{extracted_text[:600] or proc.stderr[-600:]}"
            )

        if proc.returncode != 0:
            raise HarnessError(
                f"Cursor CLI failed (exit {proc.returncode}, model={target_model}): "
                f"{proc.stderr[-800:] or extracted_text[:400]}"
            )

        structured: Optional[Dict[str, Any]] = None
        if effective_req.schema is not None:
            structured = extract_json_payload(proc.stdout)
            validate_payload(structured, effective_req.schema, label="Cursor")
            extracted_text = json.dumps(structured, ensure_ascii=False, indent=2, allow_nan=False)

        return ProviderResponse(
            provider=self.name,
            family=self.capabilities.family,
            tier=self.capabilities.tier,
            requested_model=target_model,
            observed_model=observed_model,
            text=extracted_text,
            structured=structured,
            raw_stdout=proc.stdout,
            raw_stderr=proc.stderr,
            returncode=proc.returncode,
            elapsed_sec=proc.elapsed_sec,
            command=proc.cmd,
            metadata={
                "used_brief_file": built.brief_file is not None,
                "redacted_secrets": redacted_count,
                "config_isolated": True,
            },
        )


__all__ = [
    "DEFAULT_CURSOR_MODEL",
    "CURSOR_BRIEF_THRESHOLD_CHARS",
    "FORBIDDEN_CURSOR_FLAGS",
    "resolve_cursor_binary",
    "CursorCLIProvider",
]
