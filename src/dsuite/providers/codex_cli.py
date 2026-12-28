"""OpenAI Codex CLI provider with highest-semver discovery and 0.180+ full isolation."""

from __future__ import annotations

import json
import os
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
from dsuite.core.schemas import extract_json_payload, validate_payload
from dsuite.providers.base import (
    BuiltCommand,
    DetectionInfo,
    ProviderAdapter,
    ProviderCapabilities,
    ProviderRequest,
    ProviderResponse,
    is_version_at_least,
    is_windows_script_wrapper,
    parse_semver,
    probe_binary_version,
)

DEFAULT_CODEX_MODEL = "gpt-6.3-astra"
DEFAULT_CODEX_EFFORT = "high"
DEFAULT_CODEX_VERBOSITY = "medium"

CODEX_DISABLED_FEATURES: Tuple[str, ...] = (
    "apps",
    "plugins",
    "hooks",
    "multi_agent",
    "computer_use",
    "browser_use",
)


def _discover_codex_candidates() -> List[List[str]]:
    """Collect candidate Codex CLI commands across VS Code, WindowsApps, LocalAppData, npm, PATH."""
    candidates: List[List[str]] = []
    home = Path.home()

    vscode_ext = home / ".vscode" / "extensions"
    if vscode_ext.is_dir():
        if os.name == "nt":
            for p in vscode_ext.glob("openai.chatgpt-*/bin/windows-x86_64/codex.exe"):
                if p.is_file():
                    candidates.append([str(p)])
        else:
            for p in vscode_ext.glob("openai.chatgpt-*/bin/*/codex"):
                if p.is_file():
                    candidates.append([str(p)])

    if os.name == "nt":
        program_files = os.environ.get("ProgramFiles", r"C:\Program Files")
        win_apps = Path(program_files) / "WindowsApps"
        try:
            if win_apps.is_dir():
                for pkg in win_apps.glob("OpenAI.Codex*"):
                    exe = pkg / "app" / "resources" / "codex.exe"
                    try:
                        if exe.is_file():
                            candidates.append([str(exe)])
                    except OSError:
                        continue
        except OSError:
            pass

    local_appdata = os.environ.get("LOCALAPPDATA", "")
    if local_appdata:
        codex_bin_root = Path(local_appdata) / "OpenAI" / "Codex" / "bin"
        if codex_bin_root.is_dir():
            for p in codex_bin_root.glob("*/codex.exe"):
                if p.is_file():
                    candidates.append([str(p)])

    appdata = os.environ.get("APPDATA", "")
    node_bin = shutil.which("node.exe") or shutil.which("node")
    if appdata and node_bin:
        codex_js = Path(appdata) / "npm" / "node_modules" / "@openai" / "codex" / "bin" / "codex.js"
        if codex_js.is_file():
            candidates.append([node_bin, str(codex_js)])

    for exe_name in ("codex.exe", "codex") if os.name == "nt" else ("codex",):
        found = shutil.which(exe_name)
        if found and not is_windows_script_wrapper(found):
            candidates.append([found])

    seen: set[Tuple[str, ...]] = set()
    unique: List[List[str]] = []
    for cmd in candidates:
        norm_parts: List[str] = []
        for part in cmd:
            try:
                resolved = str(Path(part).resolve())
            except OSError:
                resolved = part
            norm_parts.append(resolved.lower() if os.name == "nt" else resolved)
        key = tuple(norm_parts)
        if key not in seen:
            seen.add(key)
            unique.append(cmd)
    return unique


def resolve_codex_binary() -> Tuple[List[str], Optional[str]]:
    """Select the highest-semver Codex CLI binary across all known locations."""
    candidates = _discover_codex_candidates()
    if not candidates:
        raise HarnessError(
            "Codex CLI not found in VS Code extensions, WindowsApps, LocalAppData, npm, or PATH."
        )

    scored: List[Tuple[Tuple[int, ...], int, List[str], Optional[str]]] = []
    for cmd in candidates:
        ver = probe_binary_version(cmd)
        is_native = 1 if len(cmd) == 1 else 0
        scored.append((parse_semver(ver), is_native, cmd, ver))

    scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
    _, _, best_cmd, best_ver = scored[0]
    return list(best_cmd), best_ver


class CodexCLIProvider(ProviderAdapter):
    """Clean-room adapter for OpenAI Codex CLI (Pool 2: ChatGPT Pro / Codex)."""

    name = "codex"
    default_model = DEFAULT_CODEX_MODEL
    capabilities = ProviderCapabilities(
        tier="frontier",
        family="openai",
        supports_json_schema=True,
        supports_read_paths=False,
        supports_stdin=True,
        supports_effort=True,
        supports_verbosity=True,
        zdr_default=False,
    )

    def __init__(
        self,
        *,
        binary_cmd: Optional[Sequence[str]] = None,
        default_model: str = DEFAULT_CODEX_MODEL,
        default_effort: str = DEFAULT_CODEX_EFFORT,
        default_verbosity: str = DEFAULT_CODEX_VERBOSITY,
    ) -> None:
        self._explicit_cmd = [str(p) for p in binary_cmd] if binary_cmd else None
        self.default_model = default_model
        self.default_effort = default_effort
        self.default_verbosity = default_verbosity
        self._cached_resolution: Optional[Tuple[List[str], Optional[str]]] = None

    def resolve_command(self) -> Tuple[List[str], Optional[str]]:
        if self._explicit_cmd:
            ver = probe_binary_version(self._explicit_cmd)
            return list(self._explicit_cmd), ver
        if self._cached_resolution is None:
            self._cached_resolution = resolve_codex_binary()
        cmd, ver = self._cached_resolution
        return list(cmd), ver

    def detect(self) -> DetectionInfo:
        try:
            cmd, ver = self.resolve_command()
            modern = is_version_at_least(ver, (0, 180, 0))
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
                    "modern_isolation_0_180": modern,
                    "disabled_features": list(CODEX_DISABLED_FEATURES) if modern else [],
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
        version_override: Optional[str] = None,
        require_binary: bool = False,
    ) -> BuiltCommand:
        target_model = request.model or self.default_model
        assert_model_zdr(target_model, allow_no_zdr=request.allow_no_zdr)
        target_effort = request.effort or self.default_effort
        target_verbosity = request.verbosity or self.default_verbosity

        detected_version: Optional[str] = version_override
        if binary_cmd is not None:
            base_cmd = [str(p) for p in binary_cmd]
            if detected_version is None:
                detected_version = "0.180.0"
        else:
            try:
                base_cmd, probed_ver = self.resolve_command()
                if detected_version is None:
                    detected_version = probed_ver or "0.180.0"
            except HarnessError:
                if require_binary:
                    raise
                base_cmd = ["codex"]
                if detected_version is None:
                    detected_version = "0.180.0"

        iso_path = Path(iso_dir)
        iso_path.mkdir(parents=True, exist_ok=True)
        out_msg_path = iso_path / "_codex_last_msg.txt"

        schema_path: Optional[Path] = None
        if request.schema is not None:
            schema_path = iso_path / "_codex_output_schema.json"
            atomic_write_json(schema_path, request.schema)

        use_modern = is_version_at_least(detected_version, (0, 180, 0))
        if use_modern:
            cmd: List[str] = [
                *base_cmd,
                "exec",
                "--ephemeral",
                "--skip-git-repo-check",
                "--ignore-user-config",
                "--ignore-rules",
                "--no-read-memories",
                "--no-subagents",
                "--web-search",
                "disabled",
            ]
            for feat in CODEX_DISABLED_FEATURES:
                cmd.extend(["--disable", feat])
            cmd.extend(
                [
                    "-s",
                    "read-only",
                    "-C",
                    str(iso_path),
                    "--color",
                    "never",
                    "--model",
                    target_model,
                    "--effort",
                    target_effort,
                    "--verbosity",
                    target_verbosity,
                ]
            )
        else:
            cmd = [
                *base_cmd,
                "exec",
                "--ephemeral",
                "--skip-git-repo-check",
                "--ignore-user-config",
                "-c",
                f'model="{target_model}"',
                "-c",
                f'model_reasoning_effort="{target_effort}"',
                "-s",
                "read-only",
                "-C",
                str(iso_path),
                "--color",
                "never",
            ]

        if schema_path is not None:
            cmd.extend(["--output-schema", str(schema_path)])

        cmd.extend(["-o", str(out_msg_path), "-"])

        stdin_prompt = request.prompt
        if request.system_prompt:
            stdin_prompt = (
                f"[SYSTEM DIRECTIVE]\n{request.system_prompt}\n\n[TASK]\n{request.prompt}"
            )

        env = scrub_env()
        return BuiltCommand(
            cmd=cmd,
            env=env,
            stdin_text=stdin_prompt,
            output_file=out_msg_path,
            schema_file=schema_path,
        )

    def invoke(self, request: ProviderRequest) -> ProviderResponse:
        target_model, clean_prompt, clean_sys, clean_schema, redacted_count = self._preflight(request)
        effective_req = ProviderRequest(
            prompt=clean_prompt,
            system_prompt=clean_sys,
            model=target_model,
            effort=request.effort or self.default_effort,
            verbosity=request.verbosity or self.default_verbosity,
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

        with sandbox_dir("dsuite_codex_") as iso:
            built = self.build_command(effective_req, iso, require_binary=True)
            proc = run_isolated_process(
                built.cmd,
                cwd=iso,
                env=built.env,
                stdin_text=built.stdin_text,
                timeout_sec=effective_req.timeout_sec,
                label="Codex CLI",
                allow_recursive=effective_req.allow_recursive,
            )
            raw_content = ""
            if built.output_file is not None and built.output_file.is_file():
                raw_content = built.output_file.read_text(encoding="utf-8", errors="replace").strip()
            if not raw_content:
                raw_content = proc.stdout.strip()

        if proc.timed_out:
            raise HarnessError(
                f"Codex CLI timed out after {effective_req.timeout_sec}s "
                f"(model={target_model}). stderr={proc.stderr[-500:]}"
            )

        if proc.returncode != 0:
            raise HarnessError(
                f"Codex CLI failed (exit {proc.returncode}, model={target_model}): "
                f"{proc.stderr[-800:] or raw_content[:400]}"
            )

        structured: Optional[Dict[str, Any]] = None
        final_text = raw_content
        if effective_req.schema is not None:
            structured = extract_json_payload(raw_content)
            validate_payload(structured, effective_req.schema, label="Codex")
            final_text = json.dumps(structured, ensure_ascii=False, indent=2, allow_nan=False)

        return ProviderResponse(
            provider=self.name,
            family=self.capabilities.family,
            tier=self.capabilities.tier,
            requested_model=target_model,
            observed_model="(requested)",
            text=final_text,
            structured=structured,
            raw_stdout=proc.stdout,
            raw_stderr=proc.stderr,
            returncode=proc.returncode,
            elapsed_sec=proc.elapsed_sec,
            command=proc.cmd,
            metadata={
                "effort": effective_req.effort,
                "verbosity": effective_req.verbosity,
                "redacted_secrets": redacted_count,
            },
        )


__all__ = [
    "DEFAULT_CODEX_MODEL",
    "DEFAULT_CODEX_EFFORT",
    "DEFAULT_CODEX_VERBOSITY",
    "CODEX_DISABLED_FEATURES",
    "resolve_codex_binary",
    "CodexCLIProvider",
]
