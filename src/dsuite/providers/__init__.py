"""Clean-room provider adapters and registry exports for ``dsuite``."""

from __future__ import annotations

from dsuite.providers.agy_cli import (
    AGY_BRIEF_THRESHOLD_CHARS,
    AGY_DENY_RULES,
    DEFAULT_AGY_MODEL,
    AgyCLIProvider,
    resolve_agy_binary,
)
from dsuite.providers.base import (
    BuiltCommand,
    DetectionInfo,
    ProviderAdapter,
    ProviderCapabilities,
    ProviderRequest,
    ProviderResponse,
    invoke_with_failover,
    is_version_at_least,
    parse_semver,
    parse_semver_core,
    probe_binary_version,
)
from dsuite.providers.claude_cli import (
    DEFAULT_CLAUDE_EFFORT,
    DEFAULT_CLAUDE_MODEL,
    ClaudeCLIProvider,
    resolve_claude_binary,
)
from dsuite.providers.codex_cli import (
    CODEX_DISABLED_FEATURES,
    DEFAULT_CODEX_EFFORT,
    DEFAULT_CODEX_MODEL,
    DEFAULT_CODEX_VERBOSITY,
    CodexCLIProvider,
    resolve_codex_binary,
)
from dsuite.providers.cursor_cli import (
    CURSOR_BRIEF_THRESHOLD_CHARS,
    DEFAULT_CURSOR_MODEL,
    FORBIDDEN_CURSOR_FLAGS,
    CursorCLIProvider,
    resolve_cursor_binary,
)
from dsuite.providers.grok_cli import (
    DEFAULT_GROK_EFFORT,
    DEFAULT_GROK_MODEL,
    FORBIDDEN_GROK_FLAGS,
    GROK_BRIEF_THRESHOLD_CHARS,
    GROK_DENY_RULES,
    GROK_DISALLOWED_TOOLS,
    GROK_INSTALL_HINTS,
    GROK_ISOLATION_ENV,
    GROK_VENDOR_COMPAT_DISABLE_ENV,
    GrokCLIAdapter,
    GrokCLIProvider,
    check_grok_auth_cache,
    resolve_grok_binary,
)
from dsuite.providers.mock import MockHandler, MockProvider, MockReply
from dsuite.providers.ollama_local import (
    DEFAULT_OLLAMA_HOST,
    DEFAULT_OLLAMA_MODEL,
    OllamaLocalProvider,
    resolve_ollama_binary,
)
from dsuite.providers.registry import (
    CANONICAL_PROVIDERS,
    FRONTIER_PROVIDERS,
    OPTIONAL_FRONTIER_PROVIDERS,
    PROVIDER_ALIASES,
    canonical_provider_name,
    clear_custom_providers,
    detect_all,
    get_provider,
    list_providers,
    register_provider,
    run_doctor,
    unregister_provider,
)

__all__ = [
    # base
    "ProviderCapabilities",
    "ProviderRequest",
    "ProviderResponse",
    "DetectionInfo",
    "BuiltCommand",
    "parse_semver_core",
    "parse_semver",
    "is_version_at_least",
    "probe_binary_version",
    "ProviderAdapter",
    "invoke_with_failover",
    # claude
    "DEFAULT_CLAUDE_MODEL",
    "DEFAULT_CLAUDE_EFFORT",
    "resolve_claude_binary",
    "ClaudeCLIProvider",
    # codex
    "DEFAULT_CODEX_MODEL",
    "DEFAULT_CODEX_EFFORT",
    "DEFAULT_CODEX_VERBOSITY",
    "CODEX_DISABLED_FEATURES",
    "resolve_codex_binary",
    "CodexCLIProvider",
    # agy
    "DEFAULT_AGY_MODEL",
    "AGY_BRIEF_THRESHOLD_CHARS",
    "AGY_DENY_RULES",
    "resolve_agy_binary",
    "AgyCLIProvider",
    # cursor
    "DEFAULT_CURSOR_MODEL",
    "CURSOR_BRIEF_THRESHOLD_CHARS",
    "FORBIDDEN_CURSOR_FLAGS",
    "resolve_cursor_binary",
    "CursorCLIProvider",
    # grok (optional native x.ai/cli)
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
    # ollama
    "DEFAULT_OLLAMA_MODEL",
    "DEFAULT_OLLAMA_HOST",
    "resolve_ollama_binary",
    "OllamaLocalProvider",
    # mock
    "MockReply",
    "MockHandler",
    "MockProvider",
    # registry
    "CANONICAL_PROVIDERS",
    "FRONTIER_PROVIDERS",
    "OPTIONAL_FRONTIER_PROVIDERS",
    "PROVIDER_ALIASES",
    "canonical_provider_name",
    "register_provider",
    "unregister_provider",
    "clear_custom_providers",
    "list_providers",
    "get_provider",
    "detect_all",
    "run_doctor",
]
