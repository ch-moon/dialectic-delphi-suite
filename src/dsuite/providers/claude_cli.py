"""Anthropic Claude Code CLI provider with highest-semver discovery and clean-room flags."""

from __future__ import annotations

import json
import os
import re
import shutil
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from dsuite.core.isolation import (
    HarnessError,
    atomic_write_json,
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
    parse_semver,
    probe_binary_version,
)

DEFAULT_CLAUDE_MODEL = "claude-opus-5-6"
DEFAULT_CLAUDE_EFFORT = "high"

_CLAUDE_EXTRA_STRIP_ENV: Tuple[str, ...] = (
    "CLAUDE_CODE_USE_BEDROCK",
    "CLAUDE_CODE_USE_VERTEX",
    "CLAUDE_CODE_USE_FOUNDRY",
    "CLAUDE_CODE_SIMPLE",
)


def _discover_claude_candidates() -> List[Path]:
    """Collect candidate Claude CLI binaries in priority search locations."""
    candidates: List[Path] = []
    home = Path.home()

    vscode_ext = home / ".vscode" / "extensions"
    if vscode_ext.is_dir():
        bin_name = "claude.exe" if os.name == "nt" else "claude"
        candidates.extend(
            vscode_ext.glob(f"anthropic.claude-code-*/resources/native-binary/{bin_name}")
        )

    for name in ("claude.exe", "claude") if os.name == "nt" else ("claude",):
        p = home / ".local" / "bin" / name
        if p.is_file():
            candidates.append(p)

    appdata = os.environ.get("APPDATA", "")
    if appdata:
        npm_bin = (
            Path(appdata)
            / "npm"
            / "node_modules"
            / "@anthropic-ai"
            / "claude-code"
            / "bin"
            / "claude.exe"
        )
        if npm_bin.is_file():
            candidates.append(npm_bin)

    for exe_name in ("claude.exe", "claude") if os.name == "nt" else ("claude",):
        found = shutil.which(exe_name)
        if found and not is_windows_script_wrapper(found):
            candidates.append(Path(found))

    seen: set[str] = set()
    unique: List[Path] = []
    for cand in candidates:
        if not cand.is_file():
            continue
        try:
            key = str(cand.resolve())
        except OSError:
            key = str(cand)
        norm = key.lower() if os.name == "nt" else key
        if norm not in seen:
            seen.add(norm)
            unique.append(cand)
    return unique


def _path_version_hint(path: Path) -> str:
    match = re.search(r"claude-code-(\d+\.\d+\.\d+)", str(path))
    return match.group(1) if match else ""


def resolve_claude_binary() -> Tuple[List[str], Optional[str]]:
    """Select the highest-semver Claude CLI executable across all installed locations."""
    candidates = _discover_claude_candidates()
    if not candidates:
        raise HarnessError(
            "Claude CLI not found in VS Code extensions, ~/.local/bin, npm global modules, or PATH."
        )

    scored: List[Tuple[Tuple[int, ...], int, Path, Optional[str]]] = []
    for cand in candidates:
        probed = probe_binary_version([str(cand)])
        ver_str = probed or _path_version_hint(cand)
        is_native = 1 if (os.name != "nt" or cand.suffix.lower() == ".exe") else 0
        scored.append((parse_semver(ver_str), is_native, cand, probed or ver_str or None))

    scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
    _, _, best_path, best_ver = scored[0]
    return [str(best_path)], best_ver


class ClaudeCLIProvider(ProviderAdapter):
    """Clean-room adapter for Anthropic Claude Code CLI (Pool 1: Claude subscription)."""

    name = "claude"
    default_model = DEFAULT_CLAUDE_MODEL
    capabilities = ProviderCapabilities(
        tier="frontier",
        family="anthropic",
        supports_json_schema=True,
        supports_read_paths=True,
        supports_stdin=True,
        supports_effort=True,
        supports_verbosity=False,
        zdr_default=False,
    )

    def __init__(
        self,
        *,
        binary_cmd: Optional[Sequence[str]] = None,
        default_model: str = DEFAULT_CLAUDE_MODEL,
        default_effort: str = DEFAULT_CLAUDE_EFFORT,
    ) -> None:
        self._explicit_cmd = [str(p) for p in binary_cmd] if binary_cmd else None
        self.default_model = default_model
        self.default_effort = default_effort
        self._cached_resolution: Optional[Tuple[List[str], Optional[str]]] = None

    def resolve_command(self) -> Tuple[List[str], Optional[str]]:
        if self._explicit_cmd:
            ver = probe_binary_version(self._explicit_cmd)
            return list(self._explicit_cmd), ver
        if self._cached_resolution is None:
            self._cached_resolution = resolve_claude_binary()
        cmd, ver = self._cached_resolution
        return list(cmd), ver

    def detect(self) -> DetectionInfo:
        try:
            cmd, ver = self.resolve_command()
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
                    "isolation": [
                        "--no-session-persistence",
                        "--tools \"\"",
                        "--disable-slash-commands",
                        "--strict-mcp-config",
                        "--setting-sources \"\"",
                        "--permission-mode dontAsk",
                        "settings.disableAllHooks=true",
                        "CLAUDE_CODE_DISABLE_CLAUDE_MDS=1",
                    ],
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

    def build_command(
        self,
        request: ProviderRequest,
        iso_dir: Path,
        *,
        binary_cmd: Optional[Sequence[str]] = None,
        require_binary: bool = False,
        validate_read_paths: Optional[bool] = None,
        verified_read_files: Optional[Sequence[Any]] = None,
    ) -> BuiltCommand:
        target_model = request.model or self.default_model
        assert_model_zdr(target_model, allow_no_zdr=request.allow_no_zdr)
        target_effort = request.effort or self.default_effort

        if binary_cmd is not None:
            base_cmd = [str(p) for p in binary_cmd]
        else:
            try:
                base_cmd, _ = self.resolve_command()
            except HarnessError:
                if require_binary:
                    raise
                base_cmd = ["claude"]

        iso_path = Path(iso_dir)
        iso_path.mkdir(parents=True, exist_ok=True)

        check_exists = require_binary if validate_read_paths is None else validate_read_paths
        read_dir_args = self._prepare_read_dir_args(
            request.read_paths,
            iso_path,
            skip_sanitizer=request.skip_sanitizer,
            validate_exists=check_exists,
            verified_read_files=verified_read_files,
        )

        settings_path = iso_path / "_claude_settings.json"
        settings_payload = {
            "alwaysThinkingEnabled": target_effort != "low",
            "disableAllHooks": True,
        }
        atomic_write_json(settings_path, settings_payload)

        tools_arg = "Read,Grep,Glob" if read_dir_args else ""
        cmd: List[str] = [
            *base_cmd,
            "-p",
            "--no-session-persistence",
            "--tools",
            tools_arg,
            "--disable-slash-commands",
            "--strict-mcp-config",
            "--setting-sources",
            "",
            "--permission-mode",
            "dontAsk",
            "--output-format",
            "json",
            "--model",
            target_model,
            "--effort",
            target_effort,
            "--settings",
            str(settings_path),
        ]

        if request.schema is not None:
            clean_schema = {k: v for k, v in request.schema.items() if k != "$schema"}
            compact_schema = json.dumps(
                clean_schema, ensure_ascii=False, separators=(",", ":"), allow_nan=False
            )
            cmd.extend(["--json-schema", compact_schema])

        stdin_prompt = request.prompt
        if request.system_prompt:
            if len(request.system_prompt) <= 6000:
                cmd.extend(["--system-prompt", request.system_prompt])
            else:
                stdin_prompt = (
                    f"[SYSTEM DIRECTIVE]\n{request.system_prompt}\n\n[TASK]\n{request.prompt}"
                )

        for dir_str in read_dir_args:
            cmd.extend(["--add-dir", dir_str])

        env = scrub_env(
            extra_strip=_CLAUDE_EXTRA_STRIP_ENV,
            extra_set={"CLAUDE_CODE_DISABLE_CLAUDE_MDS": "1"},
        )
        return BuiltCommand(
            cmd=cmd,
            env=env,
            stdin_text=stdin_prompt,
            settings_file=settings_path,
        )

    def invoke(self, request: ProviderRequest) -> ProviderResponse:
        target_model, clean_prompt, clean_sys, clean_schema, redacted_count, verified_files = (
            self._preflight_with_read_files(request)
        )
        effective_req = ProviderRequest(
            prompt=clean_prompt,
            system_prompt=clean_sys,
            model=target_model,
            effort=request.effort or self.default_effort,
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

        with sandbox_dir("dsuite_claude_") as iso:
            built = self.build_command(
                effective_req,
                iso,
                require_binary=True,
                verified_read_files=verified_files if request.read_paths else None,
            )
            proc = run_isolated_process(
                built.cmd,
                cwd=iso,
                env=built.env,
                stdin_text=built.stdin_text,
                timeout_sec=effective_req.timeout_sec,
                label="Claude CLI",
                allow_recursive=effective_req.allow_recursive,
            )

        if proc.timed_out:
            raise HarnessError(
                f"Claude CLI timed out after {effective_req.timeout_sec}s "
                f"(model={target_model}). stderr={proc.stderr[-500:]}"
            )

        extracted_text, meta = unwrap_cli_envelope(proc.stdout)
        observed_model = str(meta.get("observed_model") or "") or "(requested)"

        if meta.get("is_error"):
            raise HarnessError(
                f"Claude CLI reported error (exit {proc.returncode}, model={target_model}): "
                f"{extracted_text[:600] or proc.stderr[-600:]}"
            )

        if proc.returncode != 0:
            raise HarnessError(
                f"Claude CLI failed (exit {proc.returncode}, model={target_model}): "
                f"{proc.stderr[-800:] or extracted_text[:400]}"
            )

        if "Not logged in" in extracted_text[:160]:
            raise HarnessError(f"Claude CLI authentication error: {extracted_text[:300]}")

        structured: Optional[Dict[str, Any]] = None
        if effective_req.schema is not None:
            structured = extract_json_payload(proc.stdout)
            validate_payload(structured, effective_req.schema, label="Claude")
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
                "effort": effective_req.effort,
                "redacted_secrets": redacted_count,
                "model_usage": (meta.get("raw_envelope") or {}).get("modelUsage")
                if isinstance(meta.get("raw_envelope"), dict)
                else None,
            },
        )


__all__ = [
    "DEFAULT_CLAUDE_MODEL",
    "DEFAULT_CLAUDE_EFFORT",
    "resolve_claude_binary",
    "ClaudeCLIProvider",
]
