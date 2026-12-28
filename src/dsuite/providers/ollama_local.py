"""Optional local offline Ollama provider tagged ``tier="local"``."""

from __future__ import annotations

import json
import os
import shutil
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional, Sequence, Tuple

from dsuite.core.isolation import HarnessError, scrub_env
from dsuite.core.profiles import assert_model_zdr
from dsuite.core.schemas import extract_json_payload, strict_json_loads, validate_payload
from dsuite.providers.base import (
    BuiltCommand,
    DetectionInfo,
    ProviderAdapter,
    ProviderCapabilities,
    ProviderRequest,
    ProviderResponse,
    probe_binary_version,
)

DEFAULT_OLLAMA_MODEL = "qwen2.5:7b"
DEFAULT_OLLAMA_HOST = "http://127.0.0.1:11434"
_LOOPBACK_HOSTS = frozenset({"127.0.0.1", "localhost", "::1"})


def _validate_host(base_url: str, *, allow_remote: bool = False) -> str:
    url = base_url.strip().rstrip("/")
    if not url.startswith(("http://", "https://")):
        url = "http://" + url
    parsed = urllib.parse.urlparse(url)
    host = (parsed.hostname or "").lower()
    if not allow_remote and host not in _LOOPBACK_HOSTS:
        raise HarnessError(
            f"Ollama host '{base_url}' is non-loopback. Local tier refuses remote endpoints "
            "unless allow_remote=True."
        )
    return url


def resolve_ollama_binary() -> Tuple[Optional[str], Optional[str]]:
    """Locate ``ollama`` executable if installed locally."""
    candidates: List[Path] = []
    if os.name == "nt":
        local_appdata = os.environ.get("LOCALAPPDATA", "")
        if local_appdata:
            p = Path(local_appdata) / "Programs" / "Ollama" / "ollama.exe"
            if p.is_file():
                candidates.append(p)
    found = shutil.which("ollama.exe") if os.name == "nt" else shutil.which("ollama")
    if found:
        candidates.append(Path(found))

    for cand in candidates:
        if cand.is_file():
            ver = probe_binary_version([str(cand)])
            if ver and "client version is " in ver.lower():
                ver = ver.split("version is ", 1)[-1].strip()
            return str(cand), ver
    return None, None


class OllamaLocalProvider(ProviderAdapter):
    """Offline open-weight local adapter explicitly tagged ``tier="local"``.

    Never mixed silently into frontier panels; opt-in only for offline privacy
    preprocessing or local contrast probes.
    """

    name = "ollama"
    default_model = DEFAULT_OLLAMA_MODEL
    capabilities = ProviderCapabilities(
        tier="local",
        family="local",
        supports_json_schema=True,
        supports_read_paths=False,
        supports_stdin=False,
        supports_effort=False,
        supports_verbosity=False,
        zdr_default=True,
    )

    def __init__(
        self,
        *,
        host: Optional[str] = None,
        default_model: str = DEFAULT_OLLAMA_MODEL,
        allow_remote: bool = False,
    ) -> None:
        raw_host = host or os.environ.get("OLLAMA_HOST") or DEFAULT_OLLAMA_HOST
        self.base_url = _validate_host(raw_host, allow_remote=allow_remote)
        self.default_model = default_model

    def list_local_models(self, *, timeout_sec: float = 2.0) -> List[str]:
        """Query local Ollama daemon for installed model tags; returns [] if stopped."""
        req = urllib.request.Request(f"{self.base_url}/api/tags", method="GET")
        try:
            with urllib.request.urlopen(req, timeout=timeout_sec) as resp:
                data = strict_json_loads(resp.read().decode("utf-8", errors="replace"))
            models = data.get("models") or []
            return [str(m.get("name", "")) for m in models if isinstance(m, dict) and m.get("name")]
        except Exception:
            return []

    def detect(self) -> DetectionInfo:
        binary_path, ver = resolve_ollama_binary()
        models = self.list_local_models()
        daemon_running = len(models) > 0
        if not daemon_running:
            try:
                with urllib.request.urlopen(f"{self.base_url}/api/version", timeout=1.5) as resp:
                    daemon_running = resp.status == 200
            except Exception:
                daemon_running = False

        available = bool(binary_path) or daemon_running
        return DetectionInfo(
            provider=self.name,
            available=available,
            binary_path=binary_path,
            command=(binary_path,) if binary_path else (),
            version=ver,
            tier=self.capabilities.tier,
            family=self.capabilities.family,
            details={
                "host": self.base_url,
                "daemon_running": daemon_running,
                "installed_models": models,
                "default_model": self.default_model,
            },
            error=None if available else "Ollama binary not found and local daemon unreachable.",
        )

    def build_command(
        self,
        request: ProviderRequest,
        iso_dir: Path,
        *,
        binary_cmd: Optional[Sequence[str]] = None,
        require_binary: bool = False,
    ) -> BuiltCommand:
        target_model = request.model or self.default_model
        assert_model_zdr(target_model, allow_no_zdr=request.allow_no_zdr)
        if binary_cmd is not None:
            base_cmd = [str(p) for p in binary_cmd]
        else:
            binary_path, _ = resolve_ollama_binary()
            if binary_path:
                base_cmd = [binary_path]
            elif require_binary:
                raise HarnessError("Ollama binary not found.")
            else:
                base_cmd = ["ollama"]
        cmd = [*base_cmd, "run", target_model]
        full_prompt = (
            f"[SYSTEM]\n{request.system_prompt}\n\n[USER]\n{request.prompt}"
            if request.system_prompt
            else request.prompt
        )
        return BuiltCommand(cmd=cmd, env=scrub_env(), stdin_text=full_prompt)

    def invoke(self, request: ProviderRequest) -> ProviderResponse:
        target_model, clean_prompt, clean_sys, clean_schema, redacted_count = self._preflight(request)

        messages: List[Dict[str, str]] = []
        if clean_sys:
            messages.append({"role": "system", "content": clean_sys})
        messages.append({"role": "user", "content": clean_prompt})

        body: Dict[str, Any] = {
            "model": target_model,
            "messages": messages,
            "stream": False,
        }
        if clean_schema is not None:
            body["format"] = {k: v for k, v in clean_schema.items() if k != "$schema"}

        payload_bytes = json.dumps(body, ensure_ascii=False, allow_nan=False).encode("utf-8")
        http_req = urllib.request.Request(
            f"{self.base_url}/api/chat",
            data=payload_bytes,
            headers={"Content-Type": "application/json"},
            method="POST",
        )

        t0 = time.monotonic()
        try:
            with urllib.request.urlopen(http_req, timeout=request.timeout_sec) as resp:
                raw_text = resp.read().decode("utf-8", errors="replace")
        except urllib.error.URLError as exc:
            raise HarnessError(
                f"Ollama local request failed ({self.base_url}/api/chat, model={target_model}): {exc}"
            ) from exc
        except TimeoutError as exc:
            raise HarnessError(
                f"Ollama local request timed out after {request.timeout_sec}s (model={target_model})"
            ) from exc

        elapsed = round(time.monotonic() - t0, 3)
        try:
            parsed = strict_json_loads(raw_text)
        except (ValueError, json.JSONDecodeError) as exc:
            raise HarnessError(f"Ollama returned invalid JSON response: {raw_text[:400]}") from exc

        msg = parsed.get("message") or {}
        content = str(msg.get("content") or parsed.get("response") or "").strip()
        observed_model = str(parsed.get("model") or target_model)

        structured: Optional[Dict[str, Any]] = None
        if clean_schema is not None:
            structured = extract_json_payload(content)
            validate_payload(structured, clean_schema, label="Ollama")
            content = json.dumps(structured, ensure_ascii=False, indent=2, allow_nan=False)

        return ProviderResponse(
            provider=self.name,
            family=self.capabilities.family,
            tier=self.capabilities.tier,
            requested_model=target_model,
            observed_model=observed_model,
            text=content,
            structured=structured,
            raw_stdout=raw_text,
            raw_stderr="",
            returncode=0,
            elapsed_sec=elapsed,
            command=(f"POST {self.base_url}/api/chat",),
            metadata={"redacted_secrets": redacted_count, "local_offline": True},
        )


__all__ = [
    "DEFAULT_OLLAMA_MODEL",
    "DEFAULT_OLLAMA_HOST",
    "resolve_ollama_binary",
    "OllamaLocalProvider",
]
