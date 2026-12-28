"""Evidence Parity bundler: line-numbered slicing, full-file secret gate, SHA-256 pinning."""

from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple, Union

from dsuite.core.isolation import HarnessError, atomic_write_text
from dsuite.core.sanitizer import decode_scannable_text, sanitize_text
from dsuite.core.schemas import fenced


def hash_text(text: str) -> str:
    """Return canonical lowercase SHA-256 hex digest of UTF-8 text."""
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


@dataclass(frozen=True)
class EvidenceSlice:
    """Specification for a file or line range included in an evidence bundle."""

    path: Path
    start_line: Optional[int] = None
    end_line: Optional[int] = None
    label: Optional[str] = None


@dataclass(frozen=True)
class EvidenceEntry:
    """Recorded metadata for one source entry inside a built bundle."""

    label: str
    path: str
    start_line: int
    end_line: int
    line_count: int
    char_count: int
    sha256: str
    truncated: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return {
            "label": self.label,
            "path": self.path,
            "start_line": self.start_line,
            "end_line": self.end_line,
            "line_count": self.line_count,
            "char_count": self.char_count,
            "sha256": self.sha256,
            "truncated": self.truncated,
        }


@dataclass
class EvidenceBundle:
    """Immutable-hash neutral evidence bundle for multi-family Evidence Parity."""

    markdown: str
    sha256: str
    total_chars: int
    max_chars: int
    truncated: bool
    redacted_count: int
    entries: List[EvidenceEntry] = field(default_factory=list)
    omitted_sources: List[str] = field(default_factory=list)

    def to_metadata(self) -> Dict[str, Any]:
        return {
            "sha256": self.sha256,
            "total_chars": self.total_chars,
            "max_chars": self.max_chars,
            "truncated": self.truncated,
            "redacted_count": self.redacted_count,
            "entries": [e.to_dict() for e in self.entries],
            "omitted_sources": list(self.omitted_sources),
        }

    def save(self, path: Path | str) -> Path:
        return atomic_write_text(path, self.markdown, encoding="utf-8")

    def verify_hash(self, expected_sha256: str) -> bool:
        return hash_text(self.markdown) == expected_sha256.lower()


SourceSpec = Union[
    str,
    Path,
    EvidenceSlice,
    Tuple[Union[str, Path], Optional[int], Optional[int]],
    Mapping[str, Any],
]


def _normalize_source(spec: SourceSpec) -> EvidenceSlice:
    if isinstance(spec, EvidenceSlice):
        return spec
    if isinstance(spec, (str, Path)):
        return EvidenceSlice(path=Path(spec))
    if isinstance(spec, tuple) and len(spec) == 3:
        p, s, e = spec
        return EvidenceSlice(path=Path(p), start_line=s, end_line=e)
    if isinstance(spec, Mapping):
        if "path" not in spec:
            raise HarnessError("Evidence source dict must contain 'path'.")
        return EvidenceSlice(
            path=Path(spec["path"]),
            start_line=spec.get("start_line"),
            end_line=spec.get("end_line"),
            label=spec.get("label"),
        )
    raise HarnessError(f"Unsupported evidence source spec: {type(spec).__name__}")


def _safe_display_path(file_path: Path, base_path: Optional[Path]) -> str:
    """Return a clean relative POSIX path or basename — NEVER a host absolute path."""
    resolved = file_path.resolve()
    if base_path is not None:
        try:
            return resolved.relative_to(base_path).as_posix()
        except ValueError:
            pass
    try:
        return resolved.relative_to(Path.cwd().resolve()).as_posix()
    except ValueError:
        pass
    return resolved.name


def _guess_lang(path: Path) -> str:
    ext = path.suffix.lower().lstrip(".")
    mapping = {
        "py": "python",
        "js": "javascript",
        "ts": "typescript",
        "json": "json",
        "md": "markdown",
        "yml": "yaml",
        "yaml": "yaml",
        "toml": "toml",
        "ps1": "powershell",
        "sh": "bash",
        "sql": "sql",
        "html": "html",
        "css": "css",
    }
    return mapping.get(ext, "")


def _format_numbered_lines(lines: Sequence[str], start_line: int) -> str:
    width = max(4, len(str(start_line + max(0, len(lines) - 1))))
    return "\n".join(
        f"{idx:>{width}} | {line}" for idx, line in enumerate(lines, start=start_line)
    )


def build_evidence_bundle(
    sources: Sequence[SourceSpec] = (),
    *,
    inline_notes: Optional[Sequence[Tuple[str, str]]] = None,
    max_chars: int = 80_000,
    redact: bool = False,
    title: str = "Neutral Evidence Bundle",
    base_dir: Optional[Path | str] = None,
) -> EvidenceBundle:
    """Pack files (with line numbers) and inline notes into a hash-pinned, sanitized bundle.

    Enforces:
    1. Full-file pre-flight secret scan BEFORE line slicing (`SecretLeakError` unless `redact=True`)
       so body-only slices inside multi-line PEM private keys cannot bypass scanning.
    2. Host-path stripping: emits relative paths or basenames, never local absolute paths.
    3. Line-numbered slicing (`start_line`..`end_line`, 1-indexed inclusive).
    4. Deterministic character budget (`max_chars`) with explicit truncation notice.
    5. SHA-256 hash pinning per entry and across the complete bundle.
    """
    if max_chars < 256:
        raise HarnessError(f"max_chars must be >= 256, got {max_chars}")

    clean_bundle_title, title_redacts = sanitize_text(
        title, redact=redact, source="evidence bundle title"
    )
    base_path = Path(base_dir).resolve() if base_dir is not None else None
    sections: List[str] = []
    entries: List[EvidenceEntry] = []
    omitted_sources: List[str] = []
    total_redacted = title_redacts
    any_truncated = False

    header_prefix = (
        f"# {clean_bundle_title}\n\n"
        "> Evidence Parity Contract: Every panel member receives this exact bundle.\n"
        "> Cite file labels and line numbers directly; mark anything absent as `[HYPOTHESIS]`.\n\n"
    )
    used_chars = len(header_prefix) + 256

    # 1. Inline notes
    for note_title, note_body in inline_notes or ():
        clean_title, r1 = sanitize_text(note_title, redact=redact, source=f"note title '{note_title}'")
        clean_body, r2 = sanitize_text(note_body, redact=redact, source=f"inline note '{note_title}'")
        total_redacted += r1 + r2

        section_header = f"## Note: {clean_title}\n\n"
        remaining = max_chars - used_chars - len(section_header) - 64
        if remaining <= 0:
            any_truncated = True
            omitted_sources.append(f"note:{clean_title}")
            continue

        note_truncated = False
        body_to_use = clean_body
        if len(body_to_use) > remaining:
            body_to_use = body_to_use[:remaining] + "\n... [TRUNCATED: char budget reached]"
            note_truncated = True
            any_truncated = True

        block = f"{section_header}{body_to_use}\n\n"
        sections.append(block)
        used_chars += len(block)
        entries.append(
            EvidenceEntry(
                label=f"note:{clean_title}",
                path="<inline>",
                start_line=1,
                end_line=max(1, body_to_use.count("\n") + 1),
                line_count=max(1, body_to_use.count("\n") + 1),
                char_count=len(body_to_use),
                sha256=hash_text(body_to_use),
                truncated=note_truncated,
            )
        )

    # 2. File sources (full-file scan BEFORE slicing!)
    for raw_spec in sources:
        spec = _normalize_source(raw_spec)
        file_path = spec.path
        if not file_path.is_file():
            raise HarnessError(f"Evidence source file not found: {file_path}")

        display_path = _safe_display_path(file_path, base_path)
        label = spec.label or display_path
        label, label_redacts = sanitize_text(label, redact=redact, source=f"label '{display_path}'")
        total_redacted += label_redacts

        try:
            raw_bytes = file_path.read_bytes()
        except OSError as exc:
            raise HarnessError(f"Failed to read evidence source file '{display_path}': {exc}") from exc
        raw_text = decode_scannable_text(raw_bytes)
        if raw_text is None:
            raise HarnessError(
                f"Evidence source file '{display_path}' appears to be binary or an unsupported encoding "
                "(supported text encodings: UTF-8, UTF-16 LE/BE, UTF-32 LE/BE)."
            )
        # Scan FULL file text before line slicing (preserve_lines keeps exact line numbers when redacting)
        clean_full_text, full_r_count = sanitize_text(
            raw_text,
            redact=redact,
            source=f"evidence file '{display_path}'",
            preserve_lines=True,
        )
        total_redacted += full_r_count

        all_lines = clean_full_text.splitlines()
        total_lines = len(all_lines)

        start_ln = max(1, spec.start_line or 1)
        end_ln = min(total_lines, spec.end_line) if spec.end_line is not None else total_lines
        if total_lines == 0:
            selected_lines: List[str] = []
            start_ln, end_ln = 1, 0
        elif start_ln > end_ln:
            selected_lines = []
        else:
            selected_lines = all_lines[start_ln - 1 : end_ln]

        clean_slice_text = "\n".join(selected_lines)
        # Re-check slice in case slicing created a boundary edge
        clean_slice_text, slice_r_count = sanitize_text(
            clean_slice_text,
            redact=redact,
            source=f"evidence slice '{display_path}'",
        )
        total_redacted += slice_r_count
        clean_lines = clean_slice_text.splitlines() if clean_slice_text else []
        numbered = _format_numbered_lines(clean_lines, start_ln) if clean_lines else "(empty slice)"
        lang = _guess_lang(file_path)

        slice_sha = hash_text(clean_slice_text)
        section_head = (
            f"## File: `{label}` (lines {start_ln}-{end_ln}, sha256:`{slice_sha[:12]}`)\n\n"
        )
        remaining = max_chars - used_chars - len(section_head) - 80
        if remaining <= 0:
            any_truncated = True
            omitted_sources.append(display_path)
            continue

        file_truncated = False
        body_text = numbered
        if len(body_text) > remaining:
            body_text = body_text[:remaining] + "\n... [TRUNCATED: char budget reached]"
            file_truncated = True
            any_truncated = True

        block = f"{section_head}{fenced(body_text, lang)}\n\n"
        sections.append(block)
        used_chars += len(block)

        entries.append(
            EvidenceEntry(
                label=label,
                path=display_path,
                start_line=start_ln,
                end_line=end_ln,
                line_count=len(clean_lines),
                char_count=len(body_text),
                sha256=slice_sha,
                truncated=file_truncated,
            )
        )

    body_without_hash = header_prefix + "".join(sections)
    if omitted_sources:
        body_without_hash += (
            "## Omitted Sources (Budget Exceeded)\n\n"
            + "\n".join(f"- `{item}`" for item in omitted_sources)
            + "\n\n"
        )

    content_hash = hash_text(body_without_hash)
    footer = (
        "---\n"
        f"<!-- evidence_content_sha256={content_hash} entries={len(entries)} "
        f"truncated={str(any_truncated).lower()} redacted={total_redacted} -->\n"
    )
    full_markdown = body_without_hash + footer
    bundle_sha = hash_text(full_markdown)

    return EvidenceBundle(
        markdown=full_markdown,
        sha256=bundle_sha,
        total_chars=len(full_markdown),
        max_chars=max_chars,
        truncated=any_truncated,
        redacted_count=total_redacted,
        entries=entries,
        omitted_sources=omitted_sources,
    )


__all__ = [
    "hash_text",
    "EvidenceSlice",
    "EvidenceEntry",
    "EvidenceBundle",
    "build_evidence_bundle",
]
