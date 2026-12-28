"""Clean-room process isolation, env scrubbing, tree killing, and atomic I/O."""

from __future__ import annotations

import contextlib
import json
import os
import signal
import subprocess
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Dict, Iterable, Iterator, Mapping, Optional, Sequence, Tuple


class HarnessError(RuntimeError):
    """Raised when an isolated provider harness execution fails or violates contract."""


class RecursionGuardError(HarnessError):
    """Raised when dsuite detects nested/recursive invocation via DSUITE_GUEST=1."""


DSUITE_GUEST_ENV = "DSUITE_GUEST"

# Stripped from inherited host environment before adapter-owned extra_set is merged
DEFAULT_STRIP_ENV_PREFIXES: Tuple[str, ...] = (
    "ANTIGRAVITY_",
    "OPENAI_",
    "ANTHROPIC_",
    "AWS_",
    "SLACK_",
    "GROK_",
    "XAI_",
    "GITHUB_",
    "GITLAB_",
    "OPENROUTER_",
    "AZURE_OPENAI_",
    "HF_",
    "HUGGING_FACE_",
)

DEFAULT_STRIP_ENV_SUFFIXES: Tuple[str, ...] = (
    "_API_KEY",
    "_SECRET_KEY",
    "_ACCESS_KEY",
    "_AUTH_TOKEN",
)

# Prefixes that remain forbidden even inside adapter-owned extra_set
# (GROK_ non-secret isolation flags such as GROK_HOME / GROK_DISABLE_API_KEY_AUTH
# are permitted via extra_set, while all GROK_* credential keys & *_API_KEY suffixes stay blocked).
_EXTRA_SET_FORBIDDEN_PREFIXES: Tuple[str, ...] = (
    "ANTIGRAVITY_",
    "OPENAI_",
    "ANTHROPIC_",
    "AWS_",
    "SLACK_",
    "XAI_",
    "GITHUB_",
    "GITLAB_",
    "OPENROUTER_",
    "AZURE_OPENAI_",
    "HF_",
    "HUGGING_FACE_",
)

DEFAULT_STRIP_ENV_KEYS: Tuple[str, ...] = (
    # Host RPC & vendor API keys
    "ANTIGRAVITY_LS_ADDRESS",
    "ANTIGRAVITY_CSRF_TOKEN",
    "OPENAI_API_KEY",
    "OPENAI_BASE_URL",
    "OPENAI_ORG_ID",
    "OPENAI_PROJECT_ID",
    "CODEX_API_KEY",
    "AZURE_OPENAI_API_KEY",
    "ANTHROPIC_API_KEY",
    "ANTHROPIC_AUTH_TOKEN",
    "ANTHROPIC_BASE_URL",
    "GEMINI_API_KEY",
    "GOOGLE_API_KEY",
    "XAI_API_KEY",
    "GROK_API_KEY",
    "CURSOR_API_KEY",
    "CURSOR_API_ENDPOINT",
    "GROK_BUILD_API_KEY",
    "GROK_CODE_XAI_API_KEY",
    "GROK_AUTH",
    "GROK_DEPLOYMENT_KEY",
    "GROK_AUTH_PROVIDER_COMMAND",
    "GROK_CLI_CHAT_PROXY_BASE_URL",
    "GROK_MANAGED_CONFIG_URL",
    "COHERE_API_KEY",
    "MISTRAL_API_KEY",
    # Cloud & third-party developer credentials
    "AWS_ACCESS_KEY_ID",
    "AWS_SECRET_ACCESS_KEY",
    "AWS_SESSION_TOKEN",
    "GITHUB_TOKEN",
    "GH_TOKEN",
    "GITLAB_TOKEN",
    "SLACK_TOKEN",
    "SLACK_BOT_TOKEN",
    "HF_TOKEN",
    "HUGGING_FACE_HUB_TOKEN",
)


@dataclass(frozen=True)
class ProcessResult:
    """Captured result from an isolated child CLI process."""

    returncode: int
    stdout: str
    stderr: str
    timed_out: bool
    elapsed_sec: float
    cmd: Tuple[str, ...]


def assert_not_recursive(*, allow_recursive: bool = False) -> None:
    """Fail closed if running inside an already-isolated dsuite guest subprocess."""
    if allow_recursive:
        return
    if os.environ.get(DSUITE_GUEST_ENV) == "1":
        raise RecursionGuardError(
            f"Recursive dsuite invocation blocked ({DSUITE_GUEST_ENV}=1 is set). "
            "Nested provider spawning is forbidden to prevent infinite recursion."
        )


def scrub_env(
    base_env: Optional[Mapping[str, str]] = None,
    *,
    extra_strip: Iterable[str] = (),
    extra_strip_prefixes: Iterable[str] = (),
    extra_set: Optional[Mapping[str, str]] = None,
    set_guest_flag: bool = True,
    allow_recursive: bool = False,
) -> Dict[str, str]:
    """Return a clean subprocess environment with host tokens and API keys removed.

    1. Strips all inherited env vars matching ``DEFAULT_STRIP_ENV_KEYS``,
       ``DEFAULT_STRIP_ENV_PREFIXES`` (``ANTIGRAVITY_``, ``OPENAI_``, ``ANTHROPIC_``,
       ``AWS_``, ``SLACK_``, ``GROK_``, ``XAI_``, ``GITHUB_``, ``GITLAB_``,
       ``OPENROUTER_``, ``AZURE_OPENAI_``, ``HF_``, ``HUGGING_FACE_``), and
       ``DEFAULT_STRIP_ENV_SUFFIXES`` (``_API_KEY``, ``_SECRET_KEY``, ``_ACCESS_KEY``,
       ``_AUTH_TOKEN``), while keeping OS runtime variables intact.
    2. Merges adapter-owned ``extra_set`` (e.g. ``GROK_HOME``, ``CURSOR_CONFIG_DIR``,
       ``GROK_DISABLE_API_KEY_AUTH``) while still rejecting any forbidden API keys,
       secret suffixes, or disallowed vendor prefixes.
    3. Re-enforces ``DSUITE_GUEST=1`` after merging ``extra_set`` (unless ``allow_recursive=True``).
    """
    source = os.environ if base_env is None else base_env
    strip_exact_upper = {k.upper() for k in (*DEFAULT_STRIP_ENV_KEYS, *extra_strip)}
    host_strip_prefixes_upper = tuple(
        p.upper() for p in (*DEFAULT_STRIP_ENV_PREFIXES, *extra_strip_prefixes)
    )
    extra_forbidden_prefixes_upper = tuple(
        p.upper() for p in (*_EXTRA_SET_FORBIDDEN_PREFIXES, *extra_strip_prefixes)
    )
    strip_suffixes_upper = tuple(s.upper() for s in DEFAULT_STRIP_ENV_SUFFIXES)

    def _is_forbidden_from_host(key: str) -> bool:
        ku = key.upper()
        if ku in strip_exact_upper:
            return True
        if any(ku.startswith(prefix) for prefix in host_strip_prefixes_upper):
            return True
        if any(ku.endswith(suffix) for suffix in strip_suffixes_upper):
            return True
        return False

    def _is_forbidden_in_extra_set(key: str) -> bool:
        ku = key.upper()
        if ku in strip_exact_upper:
            return True
        if any(ku.startswith(prefix) for prefix in extra_forbidden_prefixes_upper):
            return True
        if any(ku.endswith(suffix) for suffix in strip_suffixes_upper):
            return True
        return False

    cleaned: Dict[str, str] = {}
    for key, value in source.items():
        if _is_forbidden_from_host(key):
            continue
        cleaned[key] = value

    if extra_set:
        for key, value in extra_set.items():
            if _is_forbidden_in_extra_set(key):
                continue
            if os.name == "nt":
                key_upper = key.upper()
                for existing in [k for k in cleaned if k.upper() == key_upper]:
                    del cleaned[existing]
            cleaned[key] = value

    if set_guest_flag and not allow_recursive:
        if os.name == "nt":
            for existing in [k for k in cleaned if k.upper() == DSUITE_GUEST_ENV]:
                del cleaned[existing]
        cleaned[DSUITE_GUEST_ENV] = "1"
    elif set_guest_flag and DSUITE_GUEST_ENV not in cleaned:
        cleaned[DSUITE_GUEST_ENV] = "1"

    return cleaned


def kill_tree(proc: subprocess.Popen[Any], timeout_sec: float = 15.0) -> None:
    """Terminate a subprocess and its entire child process tree cleanly."""
    if proc.poll() is not None:
        return

    if os.name == "nt":
        try:
            subprocess.run(
                ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                stdout=subprocess.DEVNULL,
                stderr=subprocess.DEVNULL,
                timeout=timeout_sec,
                check=False,
            )
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass
    else:
        try:
            pgid = os.getpgid(proc.pid)
            os.killpg(pgid, signal.SIGKILL)
        except Exception:
            try:
                proc.kill()
            except Exception:
                pass

    try:
        proc.wait(timeout=min(10.0, timeout_sec))
    except Exception:
        pass


@contextlib.contextmanager
def sandbox_dir(prefix: str = "dsuite_iso_") -> Iterator[Path]:
    """Create an empty temporary clean-room directory that cleans up safely."""
    with tempfile.TemporaryDirectory(prefix=prefix, ignore_cleanup_errors=True) as tmp:
        yield Path(tmp)


def run_isolated_process(
    cmd: Sequence[str],
    cwd: Path | str,
    env: Mapping[str, str],
    *,
    stdin_text: Optional[str] = None,
    timeout_sec: int = 600,
    label: str = "CLI",
    allow_recursive: bool = False,
) -> ProcessResult:
    """Run a child process using file-handle stdio to avoid pipe deadlocks.

    IO capture files live in an isolated temporary directory separate from ``cwd``
    so the workspace directory stays completely clean.
    """
    assert_not_recursive(allow_recursive=allow_recursive)

    cmd_list = [str(part) for part in cmd]
    cwd_path = Path(cwd)
    t0 = time.monotonic()

    with tempfile.TemporaryDirectory(prefix="dsuite_io_", ignore_cleanup_errors=True) as io_tmp:
        io_dir = Path(io_tmp)
        stdout_path = io_dir / "stdout.bin"
        stderr_path = io_dir / "stderr.bin"
        stdin_path = io_dir / "stdin.bin"

        stdin_fh = None
        try:
            if stdin_text is not None:
                stdin_path.write_bytes(stdin_text.encode("utf-8"))
                stdin_fh = stdin_path.open("rb")

            popen_kwargs: Dict[str, Any] = {
                "cwd": str(cwd_path),
                "env": dict(env),
                "stdin": stdin_fh if stdin_fh is not None else subprocess.DEVNULL,
                "shell": False,
            }
            if os.name != "nt":
                popen_kwargs["start_new_session"] = True

            with stdout_path.open("wb") as out_f, stderr_path.open("wb") as err_f:
                popen_kwargs["stdout"] = out_f
                popen_kwargs["stderr"] = err_f
                try:
                    proc = subprocess.Popen(cmd_list, **popen_kwargs)
                except OSError as exc:
                    raise HarnessError(f"{label} could not be started ({cmd_list[0]}): {exc}") from exc

                try:
                    returncode = proc.wait(timeout=timeout_sec)
                    timed_out = False
                except subprocess.TimeoutExpired:
                    kill_tree(proc)
                    returncode = -1
                    timed_out = True

            elapsed = round(time.monotonic() - t0, 3)
            stdout_text = stdout_path.read_text(encoding="utf-8", errors="replace")
            stderr_text = stderr_path.read_text(encoding="utf-8", errors="replace")
            return ProcessResult(
                returncode=returncode,
                stdout=stdout_text,
                stderr=stderr_text,
                timed_out=timed_out,
                elapsed_sec=elapsed,
                cmd=tuple(cmd_list),
            )
        finally:
            if stdin_fh is not None:
                stdin_fh.close()


def atomic_write_text(path: Path | str, content: str, encoding: str = "utf-8") -> Path:
    """Atomically write UTF-8 text via sibling temporary file + ``os.replace``."""
    target = Path(path)
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_path: Optional[Path] = None
    try:
        with tempfile.NamedTemporaryFile(
            mode="w",
            encoding=encoding,
            newline="\n",
            dir=str(target.parent),
            prefix=f".{target.name}.",
            suffix=".tmp",
            delete=False,
        ) as tmp_f:
            tmp_path = Path(tmp_f.name)
            tmp_f.write(content)
            tmp_f.flush()
            os.fsync(tmp_f.fileno())
        os.replace(tmp_path, target)
        return target
    except Exception:
        if tmp_path is not None:
            try:
                tmp_path.unlink(missing_ok=True)
            except OSError:
                pass
        raise


def atomic_write_json(path: Path | str, data: Any, *, indent: int = 2) -> Path:
    """Atomically write strict UTF-8 JSON (rejecting NaN/Infinity) via ``atomic_write_text``."""
    try:
        rendered = json.dumps(data, ensure_ascii=False, indent=indent, allow_nan=False) + "\n"
    except ValueError as exc:
        raise HarnessError(f"Cannot serialize non-finite JSON value to {path}: {exc}") from exc
    return atomic_write_text(path, rendered, encoding="utf-8")


__all__ = [
    "HarnessError",
    "RecursionGuardError",
    "DSUITE_GUEST_ENV",
    "DEFAULT_STRIP_ENV_PREFIXES",
    "DEFAULT_STRIP_ENV_SUFFIXES",
    "DEFAULT_STRIP_ENV_KEYS",
    "ProcessResult",
    "assert_not_recursive",
    "scrub_env",
    "kill_tree",
    "sandbox_dir",
    "run_isolated_process",
    "atomic_write_text",
    "atomic_write_json",
]
