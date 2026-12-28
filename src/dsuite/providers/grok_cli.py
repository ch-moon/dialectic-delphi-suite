"""Official xAI Grok Build CLI (``x.ai/cli`` / ``grok``) clean-room provider adapter."""

from __future__ import annotations

import json
import os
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
from dsuite.core.schemas import (
    extract_json_payload,
    strict_json_loads,
    unwrap_cli_envelope,
    validate_payload,
)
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

DEFAULT_GROK_MODEL = "grok-4.7"
DEFAULT_GROK_EFFORT = "high"
GROK_BRIEF_THRESHOLD_CHARS = 8000

GROK_INSTALL_HINTS: Dict[str, str] = {
    "windows_powershell": "irm https://x.ai/cli/install.ps1 | iex",
    "windows_winget": "winget install --id xAI.GrokBuild -e",
    "unix_shell": "curl -fsSL https://x.ai/cli/install.sh | bash",
    "npm_package": "@xai-official/grok",
    "auth_login": "grok login",
    "auth_device": "grok login --device-auth",
    "docs_url": "https://x.ai/cli",
}

FORBIDDEN_GROK_FLAGS = frozenset(
    {
        "--yolo",
        "--always-approve",
        "--trust",
        "--trust-folder",
    }
)

GROK_DENY_RULES: Tuple[str, ...] = (
    "Bash",
    "Edit",
    "Write",
    "WebFetch",
    "MCPTool",
)

GROK_DISALLOWED_TOOLS: Tuple[str, ...] = (
    "run_terminal_cmd",
    "search_replace",
    "write",
    "web_search",
    "web_fetch",
    "Agent",
)

GROK_VENDOR_COMPAT_DISABLE_ENV: Dict[str, str] = {
    "GROK_CURSOR_SKILLS_ENABLED": "0",
    "GROK_CURSOR_RULES_ENABLED": "0",
    "GROK_CURSOR_AGENTS_ENABLED": "0",
    "GROK_CURSOR_MCPS_ENABLED": "0",
    "GROK_CURSOR_HOOKS_ENABLED": "0",
    "GROK_CURSOR_SESSIONS_ENABLED": "0",
    "GROK_CLAUDE_SKILLS_ENABLED": "0",
    "GROK_CLAUDE_RULES_ENABLED": "0",
    "GROK_CLAUDE_AGENTS_ENABLED": "0",
    "GROK_CLAUDE_MCPS_ENABLED": "0",
    "GROK_CLAUDE_HOOKS_ENABLED": "0",
    "GROK_CLAUDE_SESSIONS_ENABLED": "0",
    "GROK_CODEX_SESSIONS_ENABLED": "0",
}

GROK_ISOLATION_ENV: Dict[str, str] = {
    "GROK_DISABLE_API_KEY_AUTH": "1",
    "GROK_DISABLE_AUTOUPDATER": "1",
    "GROK_MEMORY": "0",
    "GROK_SUBAGENTS": "0",
    "GROK_WORKFLOWS": "0",
    "GROK_WEB_FETCH": "0",
    "GROK_STORAGE_MODE": "local",
    "GROK_TELEMETRY_ENABLED": "0",
    "GROK_TELEMETRY_TRACE_UPLOAD": "0",
    **GROK_VENDOR_COMPAT_DISABLE_ENV,
}

_STERILE_CONFIG_TOML = """# Ephemeral sterile dsuite clean-room config for Grok Build CLI
disable_plugins = true

[cli]
auto_update = false

[auth]
disable_api_key_auth = true

[memory]
enabled = false

[subagents]
enabled = false

[workflows]
enabled = false

[features]
telemetry = false
"""


def _is_within_dir(target: Path, parent: Path) -> bool:
    """Return True if ``target`` equals ``parent`` or is any descendant of ``parent``."""
    resolved_target = target.resolve()
    resolved_parent = parent.resolve()
    return resolved_target == resolved_parent or resolved_parent in resolved_target.parents


def _is_cursor_ide_wrapper(path: Path) -> bool:
    """Reject Cursor IDE's unrelated ``grok-build.cmd`` Electron shim (including symlinks) across all OSes."""
    candidates = [str(path)]
    try:
        resolved = str(path.resolve())
        if resolved != candidates[0]:
            candidates.append(resolved)
    except OSError:
        pass
    for raw in candidates:
        normalized = raw.replace("\\", "/").lower()
        basename = normalized.rsplit("/", 1)[-1]
        if basename.startswith("grok-build"):
            return True
        if "/programs/cursor/" in normalized or "/cursor.app/" in normalized:
            return True
    return False


def _discover_grok_candidates() -> List[Path]:
    """Collect candidate official xAI ``grok`` binaries across standard install locations."""
    candidates: List[Path] = []
    home = Path.home()

    env_override = os.environ.get("GROK_BINARY", "").strip()
    if env_override:
        p = Path(env_override)
        if p.is_file() and not _is_cursor_ide_wrapper(p):
            candidates.append(p)

    if os.name == "nt":
        for p in (
            home / ".grok" / "bin" / "grok.exe",
            home / ".local" / "bin" / "grok.exe",
        ):
            if p.is_file():
                candidates.append(p)
        local_appdata = os.environ.get("LOCALAPPDATA", "")
        if local_appdata:
            local_root = Path(local_appdata)
            for p in (
                local_root / "grok" / "bin" / "grok.exe",
                local_root / "xAI" / "GrokBuild" / "grok.exe",
                local_root / "Microsoft" / "WinGet" / "Links" / "grok.exe",
            ):
                if p.is_file():
                    candidates.append(p)
            winget_pkgs = local_root / "Microsoft" / "WinGet" / "Packages"
            if winget_pkgs.is_dir():
                for pattern in ("xAI.GrokBuild*/grok.exe", "xAI.GrokBuild*/*/grok.exe"):
                    for p in winget_pkgs.glob(pattern):
                        if p.is_file():
                            candidates.append(p)
        appdata = os.environ.get("APPDATA", "")
        if appdata:
            npm_root = Path(appdata) / "npm" / "node_modules" / "@xai-official"
            if npm_root.is_dir():
                for p in npm_root.glob("grok-win32-*/bin/grok.exe"):
                    if p.is_file():
                        candidates.append(p)
    else:
        for p in (
            home / ".grok" / "bin" / "grok",
            home / ".local" / "bin" / "grok",
            Path("/usr/local/bin/grok"),
            Path("/opt/homebrew/bin/grok"),
        ):
            if p.is_file():
                candidates.append(p)

    names = ("grok.exe", "grok.cmd", "grok") if os.name == "nt" else ("grok",)
    for exe_name in names:
        found = shutil.which(exe_name)
        if found and not is_windows_script_wrapper(found):
            cand = Path(found)
            if cand.is_file() and not _is_cursor_ide_wrapper(cand):
                candidates.append(cand)

    seen: set[str] = set()
    unique: List[Path] = []
    for cand in candidates:
        try:
            key = str(cand.resolve())
        except OSError:
            key = str(cand)
        norm = key.lower() if os.name == "nt" else key
        if norm not in seen:
            seen.add(norm)
            unique.append(cand)
    return unique


def resolve_grok_binary() -> Tuple[List[str], Optional[str]]:
    """Select the highest-semver official xAI ``grok`` CLI binary."""
    candidates = _discover_grok_candidates()
    if not candidates:
        install_hint = (
            GROK_INSTALL_HINTS["windows_powershell"]
            if os.name == "nt"
            else GROK_INSTALL_HINTS["unix_shell"]
        )
        raise HarnessError(
            "Official xAI Grok CLI ('grok') not found in ~/.grok/bin, ~/.local/bin, WinGet, or PATH. "
            f"Install via `{install_hint}` and authenticate with `grok login`, or use the default "
            "`cursor` provider seat for Grok 4.7."
        )

    scored: List[Tuple[Tuple[int, ...], int, Path, Optional[str]]] = []
    for cand in candidates:
        ver = probe_binary_version([str(cand)])
        is_native = 1 if (os.name != "nt" or cand.suffix.lower() == ".exe") else 0
        scored.append((parse_semver(ver), is_native, cand, ver))

    scored.sort(key=lambda item: (item[0], item[1]), reverse=True)
    _, _, best_path, best_ver = scored[0]
    return [str(best_path)], best_ver


def check_grok_auth_cache(grok_home: Optional[Path] = None) -> Dict[str, Any]:
    """Read-only inspection of ``~/.grok/auth.json`` without exposing token values."""
    home_dir = grok_home if grok_home is not None else (Path.home() / ".grok")
    auth_path = home_dir / "auth.json"
    if not auth_path.is_file():
        return {
            "auth_file_present": False,
            "authenticated": False,
            "issuer": None,
        }
    try:
        parsed = strict_json_loads(auth_path.read_text(encoding="utf-8", errors="replace"))
    except (OSError, ValueError, json.JSONDecodeError):
        return {
            "auth_file_present": True,
            "authenticated": False,
            "issuer": None,
        }
    if not isinstance(parsed, dict):
        return {
            "auth_file_present": True,
            "authenticated": False,
            "issuer": None,
        }
    for issuer, entry in parsed.items():
        if isinstance(entry, dict) and isinstance(entry.get("key"), str) and entry["key"].strip():
            return {
                "auth_file_present": True,
                "authenticated": True,
                "issuer": str(issuer),
            }
    return {
        "auth_file_present": True,
        "authenticated": False,
        "issuer": None,
    }


def _prepare_isolated_grok_home(
    grok_home_dir: Path,
    *,
    source_home: Optional[Path] = None,
    copy_auth: bool = False,
) -> Path:
    """Create a sterile ``GROK_HOME`` with clean config and optional auth copy.

    Validates that ``grok_home_dir`` is neither ``~/.grok`` nor any descendant BEFORE
    creating directories, and fails loudly if ``copy_auth=True`` encounters an I/O error.
    """
    home_path = Path(grok_home_dir)
    user_grok_dir = Path.home() / ".grok"
    if _is_within_dir(home_path, user_grok_dir):
        raise HarnessError(
            "GROK_HOME must be isolated to a temporary directory and must NEVER point to "
            "~/.grok or any child path inside it."
        )

    home_path.mkdir(parents=True, exist_ok=True)
    atomic_write_text(home_path / "config.toml", _STERILE_CONFIG_TOML)

    if copy_auth:
        src_dir = source_home if source_home is not None else user_grok_dir
        src_auth = src_dir / "auth.json"
        if src_auth.is_file():
            try:
                shutil.copyfile(src_auth, home_path / "auth.json")
            except OSError as exc:
                raise HarnessError(
                    f"Failed to copy Grok auth cache into isolated GROK_HOME: {exc}"
                ) from exc
    return home_path


class GrokCLIAdapter(ProviderAdapter):
    """Clean-room adapter for official xAI Grok Build CLI (``x.ai/cli`` / ``grok``).

    Security & isolation guarantees:
    - Isolates ``GROK_HOME`` to an ephemeral directory (rejecting ``~/.grok`` and any
      child path BEFORE ``mkdir``) with a sterile ``config.toml``. ``build_command()``
      defaults ``copy_auth=False`` so unit tests never copy real credentials; ``invoke()``
      copies ``auth.json`` into its managed temp dir only during execution.
    - Sets ``GROK_DISABLE_API_KEY_AUTH=1`` AND strips ``XAI_API_KEY`` / all vendor API keys
      so silent paid API failover is impossible.
    - Disables cross-vendor Claude/Cursor/Codex compat scanning via all 13
      ``GROK_{CURSOR,CLAUDE,CODEX}_*_ENABLED=0`` env vars.
    - Enforces headless read-only execution: ``--permission-mode dontAsk``,
      ``--no-subagents``, ``--no-memory``, ``--disable-web-search``,
      ``--no-plan``, ``--disallowed-tools ...``, repeatable ``--deny`` for
      ``Bash/Edit/Write/WebFetch/MCPTool``, and ``--sandbox read-only`` on POSIX
      (auto-update is disabled via ``GROK_DISABLE_AUTOUPDATER=1`` and ``config.toml``).
    - Uses native ``--prompt-file`` (``.txt``) for long prompts (>8000 chars) or leading-dash prompts.
    - Strictly forbids ``--yolo``, ``--always-approve``, ``--trust``, ``--trust-folder``,
      and ``bypassPermissions``.
    """

    name = "grok"
    default_model = DEFAULT_GROK_MODEL
    capabilities = ProviderCapabilities(
        tier="frontier",
        family="xai",
        supports_json_schema=True,
        supports_read_paths=True,
        supports_stdin=False,
        supports_effort=True,
        supports_verbosity=False,
        zdr_default=False,
    )

    def __init__(
        self,
        *,
        binary_cmd: Optional[Sequence[str]] = None,
        default_model: str = DEFAULT_GROK_MODEL,
        default_effort: str = DEFAULT_GROK_EFFORT,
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
            self._cached_resolution = resolve_grok_binary()
        cmd, ver = self._cached_resolution
        return list(cmd), ver

    def detect(self) -> DetectionInfo:
        auth_info = check_grok_auth_cache()
        sandbox_note = (
            "off (Windows: enforced via --permission-mode dontAsk + --deny)"
            if os.name == "nt"
            else "read-only (Landlock/Seatbelt)"
        )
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
                    "optional_provider": True,
                    "status": "installed",
                    "default_model": self.default_model,
                    "default_effort": self.default_effort,
                    "auth": auth_info,
                    "sandbox": sandbox_note,
                    "config_isolation": "GROK_HOME=<temp> + GROK_DISABLE_API_KEY_AUTH=1",
                    "deny_rules": list(GROK_DENY_RULES),
                    "forbidden_flags": sorted(FORBIDDEN_GROK_FLAGS),
                    "fallback_xai_seat": "cursor",
                    "install_hints": dict(GROK_INSTALL_HINTS),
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
                details={
                    "optional_provider": True,
                    "status": "not_installed",
                    "default_model": self.default_model,
                    "auth": auth_info,
                    "fallback_xai_seat": "cursor",
                    "install_hints": dict(GROK_INSTALL_HINTS),
                },
                error=str(exc),
            )

    def _build_smoke_request(self, *, timeout_sec: int = 90) -> ProviderRequest:
        return ProviderRequest(
            prompt="Reply with exactly OK.",
            model=self.default_model,
            effort="low",
            timeout_sec=timeout_sec,
        )

    def build_command(
        self,
        request: ProviderRequest,
        iso_dir: Path,
        *,
        grok_home_dir: Optional[Path] = None,
        binary_cmd: Optional[Sequence[str]] = None,
        platform_name: Optional[str] = None,
        copy_auth: bool = False,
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
                base_cmd = ["grok"]

        iso_path = Path(iso_dir)
        home_target = (
            Path(grok_home_dir)
            if grok_home_dir is not None
            else (iso_path.parent / f"{iso_path.name}_grok_home")
        )
        # Validate and prepare isolated GROK_HOME BEFORE creating workspace artifacts
        isolated_home = _prepare_isolated_grok_home(home_target, copy_auth=copy_auth)
        iso_path.mkdir(parents=True, exist_ok=True)

        # Stage single-file read_paths into iso_dir/_staged_read_paths (NEVER expose p.parent)
        # and fail-closed scan directories via ProviderAdapter.stage_read_paths().
        check_exists = require_binary if validate_read_paths is None else validate_read_paths
        validated_read_dirs = self._prepare_read_dir_args(
            request.read_paths,
            iso_path,
            skip_sanitizer=request.skip_sanitizer,
            validate_exists=check_exists,
            verified_read_files=verified_read_files,
        )

        inline_schema_arg: Optional[str] = None
        prompt_text = request.prompt
        system_rules_arg: Optional[str] = None

        if request.system_prompt:
            if len(request.system_prompt) <= 4000 and not request.system_prompt.startswith("-"):
                system_rules_arg = request.system_prompt
            else:
                prompt_text = (
                    f"[SYSTEM DIRECTIVE]\n{request.system_prompt}\n\n[TASK]\n{prompt_text}"
                )

        if request.schema is not None:
            clean_schema = {k: v for k, v in request.schema.items() if k != "$schema"}
            compact_schema = json.dumps(
                clean_schema, ensure_ascii=False, separators=(",", ":"), allow_nan=False
            )
            if len(compact_schema) <= 6000:
                inline_schema_arg = compact_schema
            else:
                pretty_schema = json.dumps(
                    clean_schema, ensure_ascii=False, indent=2, allow_nan=False
                )
                prompt_text = (
                    f"{prompt_text}\n\n"
                    "[STRICT JSON OUTPUT CONTRACT]\n"
                    "Respond ONLY with a single valid JSON object conforming strictly to this JSON Schema:\n"
                    f"```json\n{pretty_schema}\n```"
                )

        cmd: List[str] = [*base_cmd]
        brief_path: Optional[Path] = None

        if len(prompt_text) > GROK_BRIEF_THRESHOLD_CHARS or prompt_text.startswith("-"):
            brief_path = iso_path / "prompt.txt"
            atomic_write_text(brief_path, prompt_text)
            cmd.extend(["--prompt-file", str(brief_path)])
        else:
            cmd.extend(["-p", prompt_text])

        tools_arg = "read_file,list_dir,grep" if validated_read_dirs else ""
        cmd.extend(
            [
                "--cwd",
                str(iso_path),
                "--output-format",
                "json",
                "--model",
                target_model,
                "--effort",
                target_effort,
                "--permission-mode",
                "dontAsk",
                "--no-subagents",
                "--no-memory",
                "--disable-web-search",
                "--no-plan",
                "--tools",
                tools_arg,
                "--disallowed-tools",
                ",".join(GROK_DISALLOWED_TOOLS),
            ]
        )

        for deny_rule in GROK_DENY_RULES:
            cmd.extend(["--deny", deny_rule])

        for read_dir in validated_read_dirs:
            cmd.extend(["--add-dir", read_dir])

        effective_os = platform_name or os.name
        if effective_os != "nt":
            cmd.extend(["--sandbox", "read-only"])

        if system_rules_arg is not None:
            cmd.extend(["--rules", system_rules_arg])

        if inline_schema_arg is not None:
            cmd.extend(["--json-schema", inline_schema_arg])

        violating = [flag for flag in cmd if flag in FORBIDDEN_GROK_FLAGS]
        if violating or "bypassPermissions" in cmd:
            raise HarnessError(
                f"Forbidden Grok CLI flags detected: {violating or ['bypassPermissions']}"
            )

        extra_env: Dict[str, str] = {
            "GROK_HOME": str(isolated_home),
            **GROK_ISOLATION_ENV,
        }
        env = scrub_env(extra_set=extra_env)

        return BuiltCommand(
            cmd=cmd,
            env=env,
            stdin_text=None,
            settings_file=isolated_home / "config.toml",
            brief_file=brief_path,
            config_dir=isolated_home,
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

        with sandbox_dir("dsuite_grok_ws_") as iso_ws, tempfile.TemporaryDirectory(
            prefix="dsuite_grok_home_", ignore_cleanup_errors=True
        ) as home_tmp:
            built = self.build_command(
                effective_req,
                iso_ws,
                grok_home_dir=Path(home_tmp),
                copy_auth=True,
                require_binary=True,
                verified_read_files=verified_files if request.read_paths else None,
            )
            proc = run_isolated_process(
                built.cmd,
                cwd=iso_ws,
                env=built.env,
                stdin_text=None,
                timeout_sec=effective_req.timeout_sec,
                label="Grok CLI",
                allow_recursive=effective_req.allow_recursive,
            )

        if proc.timed_out:
            raise HarnessError(
                f"Grok CLI timed out after {effective_req.timeout_sec}s "
                f"(model={target_model}). stderr={proc.stderr[-500:]}"
            )

        raw_obj: Optional[Dict[str, Any]] = None
        stripped_out = proc.stdout.strip()
        if stripped_out.startswith("{"):
            try:
                parsed_out = strict_json_loads(stripped_out)
                if isinstance(parsed_out, dict):
                    raw_obj = parsed_out
                    if raw_obj.get("type") == "error":
                        raise HarnessError(
                            f"Grok CLI error (exit {proc.returncode}, model={target_model}): "
                            f"{raw_obj.get('message') or raw_obj}"
                        )
            except (ValueError, json.JSONDecodeError):
                pass

        extracted_text, meta = unwrap_cli_envelope(proc.stdout)
        raw_env = meta.get("raw_envelope") if isinstance(meta.get("raw_envelope"), dict) else raw_obj

        observed_model = str(meta.get("observed_model") or "")
        if not observed_model and isinstance(raw_env, dict):
            mu = raw_env.get("modelUsage")
            if isinstance(mu, dict) and mu:
                observed_model = ", ".join(str(k) for k in mu.keys())
        observed_model = observed_model or "(requested)"

        if meta.get("is_error"):
            raise HarnessError(
                f"Grok CLI reported error (exit {proc.returncode}, model={target_model}): "
                f"{extracted_text[:600] or proc.stderr[-600:]}"
            )

        if proc.returncode != 0:
            raise HarnessError(
                f"Grok CLI failed (exit {proc.returncode}, model={target_model}): "
                f"{proc.stderr[-800:] or extracted_text[:400]}"
            )

        structured: Optional[Dict[str, Any]] = None
        if effective_req.schema is not None:
            native_struct = None
            if isinstance(raw_env, dict):
                if isinstance(raw_env.get("structuredOutput"), dict):
                    native_struct = raw_env["structuredOutput"]
                elif isinstance(raw_env.get("structured_output"), dict):
                    native_struct = raw_env["structured_output"]
            structured = (
                native_struct
                if native_struct is not None
                else extract_json_payload(proc.stdout)
            )
            validate_payload(structured, effective_req.schema, label="Grok")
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
                "used_prompt_file": built.brief_file is not None,
                "redacted_secrets": redacted_count,
                "grok_home_isolated": True,
                "model_usage": raw_env.get("modelUsage") if isinstance(raw_env, dict) else None,
            },
        )


GrokCLIProvider = GrokCLIAdapter

__all__ = [
    "DEFAULT_GROK_MODEL",
    "DEFAULT_GROK_EFFORT",
    "GROK_BRIEF_THRESHOLD_CHARS",
    "GROK_INSTALL_HINTS",
    "FORBIDDEN_GROK_FLAGS",
    "GROK_DENY_RULES",
    "GROK_DISALLOWED_TOOLS",
    "GROK_VENDOR_COMPAT_DISABLE_ENV",
    "GROK_ISOLATION_ENV",
    "resolve_grok_binary",
    "check_grok_auth_cache",
    "GrokCLIAdapter",
    "GrokCLIProvider",
]
