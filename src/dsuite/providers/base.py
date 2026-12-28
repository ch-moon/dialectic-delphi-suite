"""Provider base interface, request/response dataclasses, and semver utilities."""

from __future__ import annotations

import abc
import os
import re
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from dsuite.core.isolation import HarnessError, assert_not_recursive, scrub_env
from dsuite.core.profiles import assert_model_zdr
from dsuite.core.sanitizer import (
    VerifiedReadFile,
    collect_verified_read_path_files,
    sanitize_json_value,
    sanitize_text,
    scan_read_paths_for_secrets,
)


@dataclass(frozen=True)
class ProviderCapabilities:
    """Static capability and trust-boundary metadata for a provider adapter."""

    tier: str  # "frontier" | "local" | "mock"
    family: str  # "anthropic" | "openai" | "google" | "xai" | "local" | "mock"
    supports_json_schema: bool = False
    supports_read_paths: bool = False
    supports_stdin: bool = False
    supports_effort: bool = False
    supports_verbosity: bool = False
    zdr_default: bool = False


@dataclass(frozen=True)
class ProviderRequest:
    """Normalized request passed into any ProviderAdapter."""

    prompt: str
    system_prompt: str = ""
    model: Optional[str] = None
    effort: Optional[str] = None
    verbosity: Optional[str] = None
    schema: Optional[Dict[str, Any]] = None
    timeout_sec: int = 600
    read_paths: Tuple[str, ...] = ()
    allow_no_zdr: bool = False
    allow_failover: bool = False
    redact_secrets: bool = False
    skip_sanitizer: bool = False
    allow_recursive: bool = False
    extra_metadata: Dict[str, Any] = field(default_factory=dict)


@dataclass
class ProviderResponse:
    """Normalized response returned by any ProviderAdapter."""

    provider: str
    family: str
    tier: str
    requested_model: str
    observed_model: str
    text: str
    structured: Optional[Dict[str, Any]] = None
    raw_stdout: str = ""
    raw_stderr: str = ""
    returncode: int = 0
    elapsed_sec: float = 0.0
    command: Tuple[str, ...] = ()
    warnings: List[str] = field(default_factory=list)
    metadata: Dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "provider": self.provider,
            "family": self.family,
            "tier": self.tier,
            "requested_model": self.requested_model,
            "observed_model": self.observed_model,
            "text": self.text,
            "structured": self.structured,
            "returncode": self.returncode,
            "elapsed_sec": self.elapsed_sec,
            "warnings": list(self.warnings),
            "metadata": dict(self.metadata),
        }


@dataclass(frozen=True)
class DetectionInfo:
    """Binary discovery and capability report for ``detect_all`` / ``doctor``."""

    provider: str
    available: bool
    binary_path: Optional[str]
    command: Tuple[str, ...]
    version: Optional[str]
    tier: str
    family: str
    details: Dict[str, Any] = field(default_factory=dict)
    error: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "provider": self.provider,
            "available": self.available,
            "binary_path": self.binary_path,
            "command": list(self.command),
            "version": self.version,
            "tier": self.tier,
            "family": self.family,
            "details": dict(self.details),
            "error": self.error,
        }


@dataclass(frozen=True)
class BuiltCommand:
    """Materialized isolated command invocation returned by ``build_command``."""

    cmd: List[str]
    env: Dict[str, str]
    stdin_text: Optional[str] = None
    output_file: Optional[Path] = None
    settings_file: Optional[Path] = None
    schema_file: Optional[Path] = None
    brief_file: Optional[Path] = None
    config_dir: Optional[Path] = None


_SEMVER_RE = re.compile(
    r"(\d+)\.(\d+)\.(\d+)(?:-([0-9A-Za-z.-]+))?"
)


def parse_semver_core(version_str: Optional[str]) -> Tuple[int, int, int]:
    """Extract ``(major, minor, patch)`` integers from a version string."""
    if not version_str:
        return (0, 0, 0)
    match = _SEMVER_RE.search(version_str)
    if not match:
        return (0, 0, 0)
    return (int(match.group(1)), int(match.group(2)), int(match.group(3)))


def parse_semver(version_str: Optional[str]) -> Tuple[int, ...]:
    """Parse a comparable semver tuple where release > prerelease for same core."""
    if not version_str:
        return (0, 0, 0, 0)
    match = _SEMVER_RE.search(version_str)
    if not match:
        return (0, 0, 0, 0)
    major, minor, patch = int(match.group(1)), int(match.group(2)), int(match.group(3))
    prerelease = match.group(4)
    if not prerelease:
        return (major, minor, patch, 1)
    if re.fullmatch(r"[0-9a-f]{6,}", prerelease.lower()):
        return (major, minor, patch, 1)
    nums = [int(tok) for tok in re.findall(r"\d+", prerelease)]
    return (major, minor, patch, 0, *nums)


def is_version_at_least(version_str: Optional[str], minimum: Tuple[int, int, int]) -> bool:
    """Compare core ``(major, minor, patch)`` against ``minimum``."""
    return parse_semver_core(version_str) >= minimum


def probe_binary_version(cmd: Sequence[str], timeout_sec: float = 10.0) -> Optional[str]:
    """Probe ``--version`` safely in an empty temp cwd with scrubbed env and no shell expansion."""
    try:
        with tempfile.TemporaryDirectory(prefix="dsuite_ver_", ignore_cleanup_errors=True) as tmp_cwd:
            env = scrub_env(
                extra_strip=("CURSOR_CONFIG_DIR", "GROK_HOME"),
                set_guest_flag=False,
            )
            proc = subprocess.run(
                [*cmd, "--version"],
                cwd=tmp_cwd,
                stdin=subprocess.DEVNULL,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=env,
                timeout=timeout_sec,
                shell=False,
                check=False,
            )
    except Exception:
        return None
    for raw in (proc.stdout, proc.stderr):
        text = raw.decode("utf-8", errors="replace").strip()
        if text:
            for line in text.splitlines():
                line = line.strip()
                if line and not line.lower().startswith("warning: could not connect"):
                    return line
    return None


def is_windows_script_wrapper(path_str: str) -> bool:
    """Return True if path is a PowerShell script that cannot be executed directly without a shell."""
    return os.name == "nt" and path_str.lower().endswith(".ps1")


def _is_exact_ok_reply(text: str) -> bool:
    """Require normalized exact ``OK`` so errors like ``Invalid token`` never pass live probes."""
    normalized = re.sub(r"[\s.!]+$", "", (text or "").strip()).upper()
    return normalized == "OK"


class ProviderAdapter(abc.ABC):
    """Abstract base class for all clean-room deliberation providers."""

    name: str = "base"
    capabilities: ProviderCapabilities = ProviderCapabilities(tier="frontier", family="unknown")
    default_model: str = ""

    def _validate_read_paths_verified(
        self, request: ProviderRequest
    ) -> Tuple[Tuple[str, ...], Tuple[VerifiedReadFile, ...]]:
        """Validate ``request.read_paths`` support, existence, and capture verified byte snapshots ONCE."""
        if not request.read_paths:
            return (), ()
        if not self.capabilities.supports_read_paths:
            raise HarnessError(
                f"Provider '{self.name}' does not support --read-path / read_paths. "
                "Use a provider with read-path support (claude, agy, grok) or pass files "
                "through a neutral evidence bundle."
            )
        resolved: List[str] = []
        for raw_rp in request.read_paths:
            raw_str = str(raw_rp).strip()
            if not raw_str or "\x00" in raw_str:
                raise HarnessError(f"Invalid read_path for provider '{self.name}': {raw_rp!r}")
            rp = Path(raw_str)
            if not rp.exists():
                raise HarnessError(f"read_path does not exist for provider '{self.name}': {raw_rp}")
            resolved.append(str(rp.resolve()))
        verified = collect_verified_read_path_files(
            resolved,
            scan_content=not request.skip_sanitizer,
        )
        return tuple(resolved), tuple(verified)

    def _validate_read_paths(self, request: ProviderRequest) -> Tuple[str, ...]:
        """Validate ``request.read_paths`` support, existence, and pre-flight secret scan."""
        resolved, _ = self._validate_read_paths_verified(request)
        return resolved

    def stage_read_paths(
        self,
        read_paths: Sequence[str | Path],
        iso_dir: Path,
        *,
        skip_sanitizer: bool = False,
        validate_exists: bool = True,
        max_files: int = 200,
        max_bytes: int = 262_144,
        verified_read_files: Optional[Sequence[VerifiedReadFile]] = None,
    ) -> List[Path]:
        """Stage BOTH single-file and directory ``read_paths`` into ``iso_dir / "_staged_read_paths"``.

        - When ``verified_read_files`` is supplied (captured during ``_preflight_with_read_files``),
          stages ONLY those immutable pre-scanned ``content_bytes`` snapshots WITHOUT re-walking or
          re-reading the host filesystem (eliminating TOCTOU races).
        - Otherwise collects verified snapshots ONCE via ``collect_verified_read_path_files`` and
          writes those exact scanned ``content_bytes`` directly into ``iso_dir / "_staged_read_paths"``
          (physically excluding ``.git``, ``node_modules``, ``.venv``, ``__pycache__``, escaping
          symlinks/junctions, and unscanned binary files).
        """
        if not read_paths and verified_read_files is None:
            return []
        if not self.capabilities.supports_read_paths:
            raise HarnessError(
                f"Provider '{self.name}' does not support --read-path / read_paths. "
                "Use a provider with read-path support (claude, agy, grok) or pass files "
                "through a neutral evidence bundle."
            )

        staged_dirs: List[Path] = []
        seen_keys: set[str] = set()

        def _append_unique(dir_path: Path) -> None:
            key = str(dir_path)
            norm_key = key.lower() if os.name == "nt" else key
            if norm_key not in seen_keys:
                seen_keys.add(norm_key)
                staged_dirs.append(dir_path)

        def _write_verified_snapshot(vfiles: Sequence[VerifiedReadFile]) -> Path:
            staged_root = Path(iso_dir) / "_staged_read_paths"
            staged_root.mkdir(parents=True, exist_ok=True)
            for vf in vfiles:
                dest = staged_root / vf.stage_relpath
                dest.parent.mkdir(parents=True, exist_ok=True)
                try:
                    dest.write_bytes(vf.content_bytes)
                except OSError as exc:
                    raise HarnessError(
                        f"Failed to stage verified read_path file '{vf.stage_relpath.as_posix()}': {exc}"
                    ) from exc
            return staged_root.resolve()

        if verified_read_files is not None:
            _append_unique(_write_verified_snapshot(verified_read_files))
            return staged_dirs

        existing_paths: List[Path] = []
        synthetic_paths: List[Path] = []
        for raw_rp in read_paths:
            raw_str = str(raw_rp).strip()
            if not raw_str or "\x00" in raw_str:
                raise HarnessError(f"Invalid read_path for provider '{self.name}': {raw_rp!r}")
            rp = Path(raw_str)
            if rp.exists():
                existing_paths.append(rp)
            elif validate_exists:
                raise HarnessError(f"read_path does not exist for provider '{self.name}': {raw_rp}")
            else:
                synthetic_paths.append(rp)

        if existing_paths:
            verified_files = collect_verified_read_path_files(
                existing_paths,
                max_files=max_files,
                max_bytes=max_bytes,
                scan_content=not skip_sanitizer,
            )
            _append_unique(_write_verified_snapshot(verified_files))

        for synth in synthetic_paths:
            _append_unique(synth)

        return staged_dirs

    def _prepare_read_dir_args(
        self,
        read_paths: Sequence[str | Path],
        iso_dir: Path,
        *,
        skip_sanitizer: bool = False,
        validate_exists: bool = True,
        verified_read_files: Optional[Sequence[VerifiedReadFile]] = None,
    ) -> List[str]:
        """Resolve ``--add-dir`` CLI strings via ``stage_read_paths`` while preserving synthetic offline paths."""
        if verified_read_files is not None:
            return [
                str(d)
                for d in self.stage_read_paths(
                    read_paths,
                    iso_dir,
                    skip_sanitizer=skip_sanitizer,
                    validate_exists=validate_exists,
                    verified_read_files=verified_read_files,
                )
            ]
        if not read_paths:
            return []
        if validate_exists:
            return [
                str(d)
                for d in self.stage_read_paths(
                    read_paths,
                    iso_dir,
                    skip_sanitizer=skip_sanitizer,
                    validate_exists=True,
                )
            ]

        existing_paths: List[str] = []
        ordered_items: List[Tuple[bool, str]] = []
        for raw_rp in read_paths:
            raw_str = str(raw_rp).strip()
            if not raw_str or "\x00" in raw_str:
                raise HarnessError(f"Invalid read_path for provider '{self.name}': {raw_rp!r}")
            if Path(raw_str).exists():
                existing_paths.append(raw_str)
                ordered_items.append((True, raw_str))
            else:
                ordered_items.append((False, raw_str))

        staged_existing = (
            self.stage_read_paths(
                existing_paths,
                iso_dir,
                skip_sanitizer=skip_sanitizer,
                validate_exists=True,
            )
            if existing_paths
            else []
        )
        result: List[str] = []
        seen: set[str] = set()
        for d in staged_existing:
            ds = str(d)
            key = ds.lower() if os.name == "nt" else ds
            if key not in seen:
                seen.add(key)
                result.append(ds)
        for is_existing, raw_str in ordered_items:
            if not is_existing:
                key = raw_str.lower() if os.name == "nt" else raw_str
                if key not in seen:
                    seen.add(key)
                    result.append(raw_str)
        return result

    def _preflight_with_read_files(
        self,
        request: ProviderRequest,
    ) -> Tuple[str, str, str, Optional[Dict[str, Any]], int, Tuple[VerifiedReadFile, ...]]:
        """Run mandatory recursion, ZDR, read_path snapshot, and secret-scanning gates before execution."""
        assert_not_recursive(allow_recursive=request.allow_recursive)
        target_model = request.model or self.default_model
        assert_model_zdr(target_model, allow_no_zdr=request.allow_no_zdr)
        _, verified_files = self._validate_read_paths_verified(request)

        if request.skip_sanitizer:
            return target_model, request.prompt, request.system_prompt, request.schema, 0, verified_files

        clean_prompt, r1 = sanitize_text(
            request.prompt,
            redact=request.redact_secrets,
            source=f"{self.name} prompt",
        )
        clean_sys, r2 = sanitize_text(
            request.system_prompt,
            redact=request.redact_secrets,
            source=f"{self.name} system_prompt",
        )
        clean_schema = request.schema
        r3 = 0
        if request.schema is not None:
            clean_schema, r3 = sanitize_json_value(
                request.schema,
                redact=request.redact_secrets,
                source=f"{self.name} schema",
            )
        return target_model, clean_prompt, clean_sys, clean_schema, r1 + r2 + r3, verified_files

    def _preflight(
        self,
        request: ProviderRequest,
    ) -> Tuple[str, str, str, Optional[Dict[str, Any]], int]:
        """Run mandatory recursion, ZDR, read_path, and secret-scanning gates before execution."""
        target_model, clean_prompt, clean_sys, clean_schema, count, _ = self._preflight_with_read_files(request)
        return target_model, clean_prompt, clean_sys, clean_schema, count

    @abc.abstractmethod
    def detect(self) -> DetectionInfo:
        """Discover installed binary/service and report version without making paid calls."""

    @abc.abstractmethod
    def build_command(
        self,
        request: ProviderRequest,
        iso_dir: Path,
        **kwargs: Any,
    ) -> BuiltCommand:
        """Construct the isolated CLI command and environment for ``request``."""

    @abc.abstractmethod
    def invoke(self, request: ProviderRequest) -> ProviderResponse:
        """Execute ``request`` in a clean-room sandbox and return ``ProviderResponse``."""

    def generate(
        self,
        prompt: str,
        *,
        system_prompt: str = "",
        model: Optional[str] = None,
        effort: Optional[str] = None,
        verbosity: Optional[str] = None,
        schema: Optional[Dict[str, Any]] = None,
        timeout_sec: int = 600,
        read_paths: Sequence[str] = (),
        allow_no_zdr: bool = False,
        allow_failover: bool = False,
        redact_secrets: bool = False,
        skip_sanitizer: bool = False,
        allow_recursive: bool = False,
        extra_metadata: Optional[Dict[str, Any]] = None,
    ) -> ProviderResponse:
        """Ergonomic keyword wrapper around ``invoke(ProviderRequest(...))``."""
        req = ProviderRequest(
            prompt=prompt,
            system_prompt=system_prompt,
            model=model,
            effort=effort,
            verbosity=verbosity,
            schema=schema,
            timeout_sec=timeout_sec,
            read_paths=tuple(str(p) for p in read_paths),
            allow_no_zdr=allow_no_zdr,
            allow_failover=allow_failover,
            redact_secrets=redact_secrets,
            skip_sanitizer=skip_sanitizer,
            allow_recursive=allow_recursive,
            extra_metadata=dict(extra_metadata or {}),
        )
        return self.invoke(req)

    def probe_live(self, *, timeout_sec: int = 90) -> Dict[str, Any]:
        """Run a lightweight read-only live probe requiring exact normalized ``OK``."""
        req = self._build_smoke_request(timeout_sec=timeout_sec)
        try:
            resp = self.invoke(req)
            ok = resp.returncode == 0 and _is_exact_ok_reply(resp.text)
            return {
                "ok": ok,
                "requested_model": resp.requested_model,
                "observed_model": resp.observed_model,
                "elapsed_sec": resp.elapsed_sec,
                "returncode": resp.returncode,
                "answer": resp.text[:120],
                "error": "" if ok else (resp.raw_stderr[-300:] or f"Unexpected reply: {resp.text[:120]}"),
            }
        except Exception as exc:
            return {
                "ok": False,
                "requested_model": req.model or self.default_model,
                "observed_model": "-",
                "elapsed_sec": 0.0,
                "returncode": -1,
                "answer": "",
                "error": str(exc)[:400],
            }

    def smoke_probe(self, *, timeout_sec: int = 90) -> Dict[str, Any]:
        """Backward-compatible alias for ``probe_live``."""
        return self.probe_live(timeout_sec=timeout_sec)

    def _build_smoke_request(self, *, timeout_sec: int = 90) -> ProviderRequest:
        return ProviderRequest(
            prompt="Reply with exactly OK.",
            model=self.default_model,
            effort="low" if self.capabilities.supports_effort else None,
            verbosity="low" if self.capabilities.supports_verbosity else None,
            timeout_sec=timeout_sec,
        )


def invoke_with_failover(
    primary: ProviderAdapter,
    request: ProviderRequest,
    fallback: Optional[ProviderAdapter] = None,
) -> ProviderResponse:
    """Invoke ``primary``; NEVER silently fail over unless ``request.allow_failover=True``."""
    try:
        return primary.invoke(request)
    except HarnessError:
        if not request.allow_failover or fallback is None:
            raise
        resp = fallback.invoke(request)
        resp.warnings.append(
            f"Explicit failover used (allow_failover=True): {primary.name} -> {fallback.name}"
        )
        return resp


__all__ = [
    "ProviderCapabilities",
    "ProviderRequest",
    "ProviderResponse",
    "DetectionInfo",
    "BuiltCommand",
    "parse_semver_core",
    "parse_semver",
    "is_version_at_least",
    "probe_binary_version",
    "is_windows_script_wrapper",
    "ProviderAdapter",
    "invoke_with_failover",
]
