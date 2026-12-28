"""Antigravity (agy) CLI provider for Google Gemini 4 neutral chair and synthesis."""

from __future__ import annotations

import json
import os
import shutil
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from dsuite.core.isolation import (
    HarnessError,
    atomic_write_json,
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

DEFAULT_AGY_MODEL = "gemini-4-neon-high"
AGY_BRIEF_THRESHOLD_CHARS = 8000

AGY_DENY_RULES: Tuple[str, ...] = (
    "write_file(*)",
    "command(*)",
    "mcp(*)",
    "execute_url(*)",
    "download_url(*)",
    "read_url(*)",
)


def resolve_agy_binary() -> Tuple[List[str], Optional[str]]:
    """Locate the installed ``agy`` CLI binary on Windows or POSIX."""
    candidates: List[Path] = []

    if os.name == "nt":
        local_appdata = os.environ.get("LOCALAPPDATA", "")
        if local_appdata:
            p = Path(local_appdata) / "agy" / "bin" / "agy.exe"
            if p.is_file():
                candidates.append(p)
    else:
        for p in (Path.home() / ".local" / "bin" / "agy", Path("/usr/local/bin/agy")):
            if p.is_file():
                candidates.append(p)

    for exe_name in ("agy.exe", "agy") if os.name == "nt" else ("agy",):
        found = shutil.which(exe_name)
        if found and not is_windows_script_wrapper(found):
            candidates.append(Path(found))

    for cand in candidates:
        if cand.is_file():
            ver = probe_binary_version([str(cand)])
            return [str(cand)], ver

    raise HarnessError("Antigravity CLI (agy) not found in %LOCALAPPDATA%\\agy\\bin or PATH.")


class AgyCLIProvider(ProviderAdapter):
    """Clean-room adapter for Antigravity ``agy`` CLI (Pool 3: Gemini 4)."""

    name = "agy"
    default_model = DEFAULT_AGY_MODEL
    capabilities = ProviderCapabilities(
        tier="frontier",
        family="google",
        supports_json_schema=True,
        supports_read_paths=True,
        supports_stdin=False,
        supports_effort=False,
        supports_verbosity=False,
        zdr_default=False,
    )

    def __init__(
        self,
        *,
        binary_cmd: Optional[Sequence[str]] = None,
        default_model: str = DEFAULT_AGY_MODEL,
    ) -> None:
        self._explicit_cmd = [str(p) for p in binary_cmd] if binary_cmd else None
        self.default_model = default_model
        self._cached_resolution: Optional[Tuple[List[str], Optional[str]]] = None

    def resolve_command(self) -> Tuple[List[str], Optional[str]]:
        if self._explicit_cmd:
            ver = probe_binary_version(self._explicit_cmd)
            return list(self._explicit_cmd), ver
        if self._cached_resolution is None:
            self._cached_resolution = resolve_agy_binary()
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
                    "deny_rules": list(AGY_DENY_RULES),
                    "brief_file_threshold": AGY_BRIEF_THRESHOLD_CHARS,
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
            model="gemini-4-neon-low",
            timeout_sec=timeout_sec,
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

        if binary_cmd is not None:
            base_cmd = [str(p) for p in binary_cmd]
        else:
            try:
                base_cmd, _ = self.resolve_command()
            except HarnessError:
                if require_binary:
                    raise
                base_cmd = ["agy"]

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

        full_prompt = request.prompt
        if request.system_prompt:
            full_prompt = (
                f"[SYSTEM DIRECTIVE]\n{request.system_prompt}\n\n[TASK]\n{request.prompt}"
            )

        permissions: Dict[str, Any] = {"deny": list(AGY_DENY_RULES)}
        brief_path: Optional[Path] = None

        if len(full_prompt) > AGY_BRIEF_THRESHOLD_CHARS:
            brief_path = iso_path / "brief.md"
            atomic_write_text(brief_path, full_prompt)
            permissions["allow"] = [
                f"read_file({iso_path.as_posix()}/*)",
                f"read_file({brief_path.as_posix()})",
            ]
            prompt_arg = (
                f"Read the file '{brief_path.name}' in the current workspace directory and "
                "follow every instruction inside it verbatim. Do not mention the wrapper file."
            )
        else:
            prompt_arg = full_prompt

        settings_path = iso_path / "_agy_settings.json"
        atomic_write_json(settings_path, {"permissions": permissions})

        schema_path: Optional[Path] = None
        if request.schema is not None:
            schema_path = iso_path / "_agy_schema.json"
            clean_schema = {k: v for k, v in request.schema.items() if k != "$schema"}
            atomic_write_json(schema_path, clean_schema)

        cmd: List[str] = [
            *base_cmd,
            "-p",
            prompt_arg,
            "--model",
            target_model,
            "--mode",
            "accept-edits",
            "--disable-slash-commands",
            "--sandbox",
            "--output-format",
            "json",
            "--settings",
            str(settings_path),
        ]

        if schema_path is not None:
            cmd.extend(["--json-schema", str(schema_path)])

        for dir_str in read_dir_args:
            cmd.extend(["--add-dir", dir_str])

        env = scrub_env()
        return BuiltCommand(
            cmd=cmd,
            env=env,
            stdin_text=None,
            settings_file=settings_path,
            schema_file=schema_path,
            brief_file=brief_path,
        )

    def invoke(self, request: ProviderRequest) -> ProviderResponse:
        target_model, clean_prompt, clean_sys, clean_schema, redacted_count, verified_files = (
            self._preflight_with_read_files(request)
        )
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

        with sandbox_dir("dsuite_agy_") as iso:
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
                stdin_text=None,
                timeout_sec=effective_req.timeout_sec,
                label="Agy CLI",
                allow_recursive=effective_req.allow_recursive,
            )

        if proc.timed_out:
            raise HarnessError(
                f"Agy CLI timed out after {effective_req.timeout_sec}s "
                f"(model={target_model}). stderr={proc.stderr[-500:]}"
            )

        extracted_text, meta = unwrap_cli_envelope(proc.stdout)
        observed_model = str(meta.get("observed_model") or "") or "(requested)"

        if meta.get("is_error"):
            raise HarnessError(
                f"Agy CLI reported error (exit {proc.returncode}, model={target_model}): "
                f"{extracted_text[:600] or proc.stderr[-600:]}"
            )

        if proc.returncode != 0:
            raise HarnessError(
                f"Agy CLI failed (exit {proc.returncode}, model={target_model}): "
                f"{proc.stderr[-800:] or extracted_text[:400]}"
            )

        structured: Optional[Dict[str, Any]] = None
        if effective_req.schema is not None:
            structured = extract_json_payload(proc.stdout)
            validate_payload(structured, effective_req.schema, label="Agy")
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
            },
        )


__all__ = [
    "DEFAULT_AGY_MODEL",
    "AGY_BRIEF_THRESHOLD_CHARS",
    "AGY_DENY_RULES",
    "resolve_agy_binary",
    "AgyCLIProvider",
]
