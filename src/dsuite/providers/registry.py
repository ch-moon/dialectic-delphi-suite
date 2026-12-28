"""Provider registry, fault-isolated auto-detection, and structured ``doctor`` diagnostics."""

from __future__ import annotations

import concurrent.futures
import datetime
import platform
import sys
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple, Type, Union

from dsuite.core.evidence import hash_text
from dsuite.core.isolation import HarnessError
from dsuite.core.profiles import resolve_xai_provider
from dsuite.providers.agy_cli import AgyCLIProvider
from dsuite.providers.base import DetectionInfo, ProviderAdapter
from dsuite.providers.claude_cli import ClaudeCLIProvider
from dsuite.providers.codex_cli import CodexCLIProvider
from dsuite.providers.cursor_cli import CursorCLIProvider
from dsuite.providers.grok_cli import GrokCLIAdapter
from dsuite.providers.mock import MockProvider
from dsuite.providers.ollama_local import OllamaLocalProvider

ProviderEntry = Union[ProviderAdapter, Type[ProviderAdapter]]

CANONICAL_PROVIDERS: Tuple[str, ...] = (
    "claude",
    "codex",
    "agy",
    "cursor",
    "grok",
    "ollama",
    "mock",
)

FRONTIER_PROVIDERS: Tuple[str, ...] = (
    "claude",
    "codex",
    "agy",
    "cursor",
)

OPTIONAL_FRONTIER_PROVIDERS: Tuple[str, ...] = (
    "grok",
)

PROVIDER_ALIASES: Dict[str, str] = {
    "anthropic": "claude",
    "claude-code": "claude",
    "claude_cli": "claude",
    "openai": "codex",
    "codex_cli": "codex",
    "gemini": "agy",
    "google": "agy",
    "antigravity": "agy",
    "agy_cli": "agy",
    "cursor-grok": "cursor",
    "cursor-agent": "cursor",
    "cursor_cli": "cursor",
    "xai": "cursor",
    "grok-cli": "grok",
    "grok_cli": "grok",
    "grok-build": "grok",
    "grok_build": "grok",
    "xai-cli": "grok",
    "local": "ollama",
    "ollama_local": "ollama",
}

_BUILTIN_FACTORIES: Dict[str, Type[ProviderAdapter]] = {
    "claude": ClaudeCLIProvider,
    "codex": CodexCLIProvider,
    "agy": AgyCLIProvider,
    "cursor": CursorCLIProvider,
    "grok": GrokCLIAdapter,
    "ollama": OllamaLocalProvider,
    "mock": MockProvider,
}

_CUSTOM_REGISTRY: Dict[str, ProviderEntry] = {}


def canonical_provider_name(name: str) -> str:
    """Resolve provider aliases to canonical registry keys."""
    key = (name or "").strip().lower()
    return PROVIDER_ALIASES.get(key, key)


def resolve_provider_name(
    name: str,
    *,
    profile: Optional[str] = None,
    grok_backend: Optional[str] = None,
) -> str:
    """Resolve provider alias with profile-aware ``xai`` routing.

    ``xai`` resolves to ``"grok"`` when ``profile`` is ``"grok_native"`` (or
    ``grok_backend="grok"``), and to ``"cursor"`` otherwise.
    """
    key = (name or "").strip().lower()
    if key == "xai" and (profile is not None or grok_backend is not None):
        return resolve_xai_provider(profile or "standard", grok_backend=grok_backend)
    return canonical_provider_name(name)


def register_provider(name: str, provider_or_cls: ProviderEntry) -> None:
    """Register or override a provider instance or class by name (useful for testing/extensions)."""
    key = canonical_provider_name(name)
    _CUSTOM_REGISTRY[key] = provider_or_cls


def unregister_provider(name: str) -> None:
    """Remove a custom provider override if present."""
    key = canonical_provider_name(name)
    _CUSTOM_REGISTRY.pop(key, None)


def clear_custom_providers() -> None:
    """Reset all custom provider overrides."""
    _CUSTOM_REGISTRY.clear()


def list_providers() -> List[str]:
    """Return canonical provider names including any custom registrations."""
    names = list(CANONICAL_PROVIDERS)
    for custom in sorted(_CUSTOM_REGISTRY):
        if custom not in names:
            names.append(custom)
    return names


def get_provider(name: str, **kwargs: Any) -> ProviderAdapter:
    """Instantiate or retrieve a ProviderAdapter by canonical name or alias."""
    key = canonical_provider_name(name)
    if key in _CUSTOM_REGISTRY:
        entry = _CUSTOM_REGISTRY[key]
        if isinstance(entry, ProviderAdapter):
            return entry
        return entry(**kwargs)

    cls = _BUILTIN_FACTORIES.get(key)
    if cls is None:
        available = ", ".join(list_providers())
        raise HarnessError(f"Unknown provider '{name}'. Available providers: {available}")
    return cls(**kwargs)


def _fallback_tier_and_family(name: str) -> Tuple[str, str]:
    cls = _BUILTIN_FACTORIES.get(name)
    if cls is not None:
        return cls.capabilities.tier, cls.capabilities.family
    return "frontier", "unknown"


def detect_all(
    providers: Optional[Sequence[str]] = None,
) -> Dict[str, DetectionInfo]:
    """Detect binary availability and versions across providers in parallel (fault-isolated)."""
    targets = (
        [canonical_provider_name(p) for p in providers]
        if providers is not None
        else ["claude", "codex", "agy", "cursor", "grok", "ollama"]
    )
    results: Dict[str, DetectionInfo] = {}

    def _detect_one(name: str) -> Tuple[str, DetectionInfo]:
        try:
            adapter = get_provider(name)
            return name, adapter.detect()
        except Exception as exc:
            tier, family = _fallback_tier_and_family(name)
            return name, DetectionInfo(
                provider=name,
                available=False,
                binary_path=None,
                command=(),
                version=None,
                tier=tier,
                family=family,
                error=str(exc),
            )

    with concurrent.futures.ThreadPoolExecutor(max_workers=max(1, len(targets))) as pool:
        futs = [pool.submit(_detect_one, name) for name in targets]
        for fut in concurrent.futures.as_completed(futs):
            name, info = fut.result()
            results[name] = info

    return {name: results[name] for name in targets if name in results}


def _snapshot_cursor_user_config() -> str:
    """Snapshot ``~/.cursor`` existence and ``cli-config.json`` hash so newly created files are caught."""
    cursor_dir = Path.home() / ".cursor"
    if not cursor_dir.exists():
        return "DIR_MISSING"
    cfg_path = cursor_dir / "cli-config.json"
    if not cfg_path.is_file():
        return "FILE_MISSING"
    try:
        raw = cfg_path.read_bytes()
        return f"FILE:{len(raw)}:{hash_text(raw.decode('latin-1'))}"
    except OSError:
        return "FILE_UNREADABLE"


def _snapshot_grok_user_config() -> str:
    """Snapshot ``~/.grok`` existence, top-level files, and ``sessions/`` listing."""
    grok_dir = Path.home() / ".grok"
    if not grok_dir.exists():
        return "DIR_MISSING"
    if not grok_dir.is_dir():
        return "NOT_A_DIR"
    parts: List[str] = []
    try:
        for entry in sorted(grok_dir.iterdir(), key=lambda p: p.name):
            if entry.is_file():
                try:
                    raw = entry.read_bytes()
                    parts.append(f"F:{entry.name}:{len(raw)}:{hash_text(raw.decode('latin-1'))}")
                except OSError:
                    parts.append(f"F:{entry.name}:unreadable")
            elif entry.is_dir() and entry.name == "sessions":
                try:
                    sess_items = sorted(p.name for p in entry.iterdir())
                    parts.append(f"D:sessions:{','.join(sess_items)}")
                except OSError:
                    parts.append("D:sessions:unreadable")
    except OSError:
        return "DIR_UNREADABLE"
    if not parts:
        return "DIR_EMPTY"
    return "DIR:" + hash_text("\n".join(parts))


def run_doctor(
    *,
    live: bool = False,
    providers: Optional[Sequence[str]] = None,
    timeout_sec: int = 90,
) -> Dict[str, Any]:
    """Run offline detection (and optional live read-only smoke probes) returning JSON report.

    Snapshots ``~/.cursor`` and ``~/.grok`` BEFORE ``detect_all()`` so any side-effect
    file creation during version probing or live execution is caught. Isolates per-provider
    configuration errors (e.g., invalid ``OLLAMA_HOST``) without aborting other providers.
    """
    from dsuite import __version__

    explicit_selection = providers is not None
    targets = (
        [canonical_provider_name(p) for p in providers]
        if providers is not None
        else ["claude", "codex", "agy", "cursor", "grok", "ollama"]
    )

    # Snapshot user config directories BEFORE detection or live probing
    cursor_cfg_before = _snapshot_cursor_user_config()
    grok_cfg_before = _snapshot_grok_user_config()

    detected = detect_all(targets)
    live_results: Dict[str, Dict[str, Any]] = {}

    if live:
        live_targets: List[str] = []
        for name in targets:
            info = detected[name]
            if not info.available:
                continue
            if explicit_selection or name in FRONTIER_PROVIDERS:
                live_targets.append(name)
            elif name in OPTIONAL_FRONTIER_PROVIDERS:
                auth = info.details.get("auth") if isinstance(info.details, dict) else None
                if isinstance(auth, dict) and auth.get("authenticated") is True:
                    live_targets.append(name)

        def _probe_one(name: str) -> Tuple[str, Dict[str, Any]]:
            try:
                adapter = get_provider(name)
                return name, adapter.probe_live(timeout_sec=timeout_sec)
            except Exception as exc:
                return name, {
                    "ok": False,
                    "requested_model": "",
                    "observed_model": "-",
                    "elapsed_sec": 0.0,
                    "returncode": -1,
                    "answer": "",
                    "error": str(exc)[:400],
                }

        if live_targets:
            with concurrent.futures.ThreadPoolExecutor(max_workers=len(live_targets)) as pool:
                futs = [pool.submit(_probe_one, name) for name in live_targets]
                for fut in concurrent.futures.as_completed(futs):
                    name, probe = fut.result()
                    live_results[name] = probe

    cursor_cfg_after = _snapshot_cursor_user_config()
    cursor_cfg_untouched = cursor_cfg_before == cursor_cfg_after
    grok_cfg_after = _snapshot_grok_user_config()
    grok_cfg_untouched = grok_cfg_before == grok_cfg_after

    provider_reports: Dict[str, Dict[str, Any]] = {}
    required_checked = (
        list(targets)
        if explicit_selection
        else [n for n in targets if n in FRONTIER_PROVIDERS]
    )

    frontier_detected = 0
    frontier_live_ok = 0
    optional_detected = 0
    optional_live_ok = 0
    local_detected = 0

    for name in targets:
        info = detected[name]
        entry = info.to_dict()
        is_optional = name in OPTIONAL_FRONTIER_PROVIDERS and not explicit_selection
        if is_optional:
            entry["optional_provider"] = True
            entry["status"] = "installed" if info.available else "not_installed"
        if name in live_results:
            entry["live_probe"] = live_results[name]
        provider_reports[name] = entry

        if name in FRONTIER_PROVIDERS:
            if info.available:
                frontier_detected += 1
            if live and live_results.get(name, {}).get("ok") is True:
                frontier_live_ok += 1
        elif name in OPTIONAL_FRONTIER_PROVIDERS:
            if info.available:
                optional_detected += 1
            if live and live_results.get(name, {}).get("ok") is True:
                optional_live_ok += 1
        elif info.tier == "local" and info.available:
            local_detected += 1

    if live:
        # When an optional frontier provider (e.g. native `grok`) IS installed and
        # authenticated, its live probe MUST also pass for `all_ok` to stay True.
        required_live_names = list(required_checked)
        if not explicit_selection:
            for opt_name in OPTIONAL_FRONTIER_PROVIDERS:
                if opt_name in live_results and opt_name not in required_live_names:
                    required_live_names.append(opt_name)
        req_live_ok = sum(
            1 for n in required_live_names if live_results.get(n, {}).get("ok") is True
        )
        all_ok = (
            len(required_live_names) > 0
            and req_live_ok == len(required_live_names)
            and cursor_cfg_untouched
            and grok_cfg_untouched
        )
    else:
        req_det_ok = sum(1 for n in required_checked if detected[n].available)
        all_ok = (
            len(required_checked) > 0
            and req_det_ok == len(required_checked)
            and cursor_cfg_untouched
            and grok_cfg_untouched
        )

    opt_total = len([n for n in targets if n in OPTIONAL_FRONTIER_PROVIDERS])
    return {
        "dsuite_version": __version__,
        "python_version": sys.version.split()[0],
        "platform": platform.platform(),
        "live": live,
        "timestamp_utc": datetime.datetime.now(datetime.timezone.utc).isoformat(),
        "all_ok": all_ok,
        "cursor_user_config_untouched": cursor_cfg_untouched,
        "grok_user_config_untouched": grok_cfg_untouched,
        "providers": provider_reports,
        "summary": {
            "frontier_detected": frontier_detected,
            "frontier_total": len([n for n in targets if n in FRONTIER_PROVIDERS]),
            "frontier_live_ok": frontier_live_ok if live else None,
            "optional_frontier_detected": optional_detected,
            "optional_frontier_total": opt_total,
            "optional_frontier_live_ok": optional_live_ok if live and opt_total > 0 else None,
            "local_detected": local_detected,
        },
    }


__all__ = [
    "CANONICAL_PROVIDERS",
    "FRONTIER_PROVIDERS",
    "OPTIONAL_FRONTIER_PROVIDERS",
    "PROVIDER_ALIASES",
    "canonical_provider_name",
    "resolve_provider_name",
    "register_provider",
    "unregister_provider",
    "clear_custom_providers",
    "list_providers",
    "get_provider",
    "detect_all",
    "run_doctor",
]
