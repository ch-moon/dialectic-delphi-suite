#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""Zero-dependency repository, manifest, schema, catalog, PII hygiene, and syntax validator.

Usage:
    python -X utf8 scripts/validate.py
"""

from __future__ import annotations

import json
import os
import py_compile
import re
import sys
import tempfile
from pathlib import Path
from typing import Any

try:
    import tomllib  # Python 3.11+
except ImportError:  # Python 3.10 fallback
    tomllib = None  # type: ignore[assignment]


REPO_ROOT = Path(__file__).resolve().parent.parent

REQUIRED_SCHEMA_FILES = frozenset(
    {
        "aar_schema.json",
        "ahp_schema.json",
        "anchor_schema.json",
        "decision_gate.schema.json",
        "delphi_verdict_schema.json",
        "di_schema.json",
        "fmea_schema.json",
        "idea_schema.json",
        "ngt_schema.json",
        "persona_schema.json",
        "premortem_schema.json",
        "redteam_schema.json",
        "soda_schema.json",
        "triage_schema.json",
    }
)

REQUIRED_CORE_MODULES = (
    "src/dsuite/providers/grok_cli.py",
    "src/dsuite/core/guides.py",
    "src/dsuite/core/gates.py",
    "src/dsuite/methods/demo.py",
)

ALLOWED_ANTIGRAVITY_FIELDS = frozenset(
    {
        "name",
        "displayName",
        "version",
        "description",
        "logo",
        "suggestedPrompts",
        "author",
        "homepage",
        "repository",
        "disabled",
    }
)

ALLOWED_LOGO_EXTENSIONS = frozenset({".svg", ".png", ".jpg", ".jpeg", ".webp"})
EXPECTED_SKILLS = frozenset({"claude-code-delegate", "dialectic-goal-loop"})
EXPECTED_AGENTS = frozenset({"delphi", "dialectic"})
EXPECTED_SEATS = (
    "anthropic-claude.md",
    "codex.md",
    "agy.md",
    "cursor-grok.md",
    "grok-cli.md",
)
FORBIDDEN_SEAT_FILES = ("claude.md", "CLAUDE.md")
FORBIDDEN_BLOAT_FILES = ("hooks.json", "mcp_config.json", "rules/AGENTS.md")
EXPECTED_EXAMPLES = (
    "panel_spec.json",
    "panel_spec_grok_native.json",
    "ahp_spec.json",
    "sample_plan.md",
)
MAX_THIN_SKILL_LINES = 80

# Generic user-home path guards (never embed personal usernames in tracked source).
# Set optional DSUITE_FORBIDDEN_USER=<name> locally to also scan for a custom username.
def _build_forbidden_pii_patterns() -> tuple[tuple[str, re.Pattern[str]], ...]:
    patterns: list[tuple[str, re.Pattern[str]]] = [
        ("Windows user home path", re.compile(re.escape("C:\\" + "Users\\"), re.IGNORECASE)),
        ("POSIX-style Windows user path", re.compile(re.escape("C:/" + "Users/"), re.IGNORECASE)),
        ("macOS user home path", re.compile(r"(?<![A-Za-z0-9_])/" + "Users/[A-Za-z0-9._-]+/")),
        ("Linux user home path", re.compile(r"(?<![A-Za-z0-9_])/" + "home/[A-Za-z0-9._-]+/")),
    ]
    custom_user = os.environ.get("DSUITE_FORBIDDEN_USER", "").strip()
    if custom_user:
        patterns.append(
            (
                "Custom forbidden user (DSUITE_FORBIDDEN_USER)",
                re.compile(r"(?<![A-Za-z0-9_])" + re.escape(custom_user) + r"(?![A-Za-z0-9_])", re.IGNORECASE),
            )
        )
    return tuple(patterns)


SKIP_DIR_NAMES = frozenset(
    {
        ".git",
        "__pycache__",
        "dist",
        "build",
        ".eggs",
        ".pytest_cache",
        ".mypy_cache",
        ".ruff_cache",
        ".venv",
        "venv",
        "runs",
        "history",
    }
)

BINARY_SUFFIXES = frozenset(
    {".png", ".jpg", ".jpeg", ".webp", ".gif", ".ico", ".pyc", ".pyo", ".whl", ".zip", ".gz", ".exe", ".dll", ".so"}
)

OVERCLAIM_PATTERN = re.compile(r"all\s+15\s+deterministic\b", re.IGNORECASE)


class ValidationRunner:
    def __init__(self) -> None:
        self.passed: list[str] = []
        self.errors: list[str] = []

    def ok(self, label: str) -> None:
        self.passed.append(label)
        print(f"  [PASS] {label}")

    def fail(self, label: str, detail: str) -> None:
        msg = f"{label}: {detail}"
        self.errors.append(msg)
        print(f"  [FAIL] {msg}")


def parse_yaml_frontmatter(path: Path) -> tuple[dict[str, Any] | None, str, str | None]:
    """Minimal stdlib YAML frontmatter parser supporting block scalars and booleans."""
    text = path.read_text(encoding="utf-8")
    if text.startswith("\ufeff"):
        text = text[1:]
    lines = text.splitlines()
    if not lines or lines[0].strip() != "---":
        return None, text, "missing opening '---' frontmatter delimiter"

    end_idx = None
    for idx in range(1, len(lines)):
        if lines[idx].strip() == "---":
            end_idx = idx
            break
    if end_idx is None:
        return None, text, "missing closing '---' frontmatter delimiter"

    fm_lines = lines[1:end_idx]
    body = "\n".join(lines[end_idx + 1 :])
    data: dict[str, Any] = {}
    i = 0
    while i < len(fm_lines):
        raw = fm_lines[i]
        stripped = raw.strip()
        if not stripped or stripped.startswith("#"):
            i += 1
            continue
        match = re.match(r"^([A-Za-z_][A-Za-z0-9_-]*)\s*:\s*(.*)$", raw)
        if not match:
            return None, body, f"invalid YAML line {i + 2}: {raw!r}"
        key, val = match.group(1), match.group(2).strip()
        if val in (">", ">-", "|", "|-"):
            block_lines: list[str] = []
            i += 1
            while i < len(fm_lines):
                nxt = fm_lines[i]
                if nxt.startswith((" ", "\t")) or nxt.strip() == "":
                    block_lines.append(nxt.strip())
                    i += 1
                else:
                    break
            joiner = " " if val.startswith(">") else "\n"
            data[key] = joiner.join(part for part in block_lines if part).strip()
            continue
        if (val.startswith('"') and val.endswith('"')) or (
            val.startswith("'") and val.endswith("'")
        ):
            data[key] = val[1:-1]
        elif val.lower() == "true":
            data[key] = True
        elif val.lower() == "false":
            data[key] = False
        else:
            data[key] = val
        i += 1
    return data, body, None


def _has_honest_10_1_4_breakdown(text: str) -> bool:
    low = text.lower()
    return ("10 cli" in low or "10 runnable" in low) and ("rcf" in low) and ("4 " in low or "4 cataloged" in low or "4 roadmap" in low)


def validate_antigravity_manifest(v: ValidationRunner) -> dict[str, Any] | None:
    path = REPO_ROOT / "plugin.json"
    if not path.is_file():
        v.fail("plugin.json", "file not found")
        return None
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        v.fail("plugin.json", f"invalid JSON: {exc}")
        return None
    if not isinstance(data, dict):
        v.fail("plugin.json", "root must be a JSON object")
        return None

    unknown = sorted(set(data.keys()) - ALLOWED_ANTIGRAVITY_FIELDS)
    if unknown:
        v.fail("plugin.json", f"unknown top-level fields not allowed: {unknown}")
        return None

    if data.get("name") != "dialectic-delphi-suite":
        v.fail("plugin.json", f"expected name='dialectic-delphi-suite', got {data.get('name')!r}")
        return None

    version = data.get("version")
    if not isinstance(version, str) or not re.match(r"^\d+\.\d+\.\d+", version):
        v.fail("plugin.json", f"invalid semantic version: {version!r}")
        return None

    desc = data.get("description")
    if not isinstance(desc, str) or len(desc.strip()) < 10:
        v.fail("plugin.json", "description must be a meaningful non-empty string")
        return None

    logo = data.get("logo")
    if not isinstance(logo, str) or not logo:
        v.fail("plugin.json", "logo field must be set (e.g. 'assets/logo.svg')")
        return None
    if logo.startswith(("http://", "https://", "/", "\\")) or ".." in Path(logo).parts:
        v.fail("plugin.json", f"logo must be a safe relative path, got {logo!r}")
        return None
    logo_path = REPO_ROOT / logo
    if logo_path.suffix.lower() not in ALLOWED_LOGO_EXTENSIONS or not logo_path.is_file():
        v.fail("plugin.json", f"logo file missing or unsupported extension: {logo}")
        return None

    prompts = data.get("suggestedPrompts")
    if prompts is not None:
        if (
            not isinstance(prompts, list)
            or not (1 <= len(prompts) <= 3)
            or not all(isinstance(p, str) and p.strip() for p in prompts)
        ):
            v.fail("plugin.json", "suggestedPrompts must be a list of 1..3 non-empty strings")
            return None

    for forbidden in FORBIDDEN_BLOAT_FILES:
        if (REPO_ROOT / forbidden).exists():
            v.fail("plugin.json / zero-bloat", f"forbidden file exists: {forbidden}")
            return None

    v.ok(f"plugin.json (v{version}, strict Antigravity fields, zero hooks/rules/MCP)")
    return data


def validate_version_sync(v: ValidationRunner, expected_version: str) -> None:
    init_path = REPO_ROOT / "src" / "dsuite" / "__init__.py"
    if not init_path.is_file():
        v.fail("src/dsuite/__init__.py", "file not found")
        return
    text = init_path.read_text(encoding="utf-8")
    m = re.search(r'__version__\s*=\s*["\']([^"\']+)["\']', text)
    if not m:
        v.fail("src/dsuite/__init__.py", "could not find __version__ assignment")
        return
    pkg_ver = m.group(1)
    if pkg_ver != expected_version:
        v.fail("version sync", f"src/dsuite/__init__.py ({pkg_ver}) != plugin.json ({expected_version})")
        return
    v.ok(f"version sync (dsuite.__version__ == plugin.json == {expected_version})")


def validate_multi_host_manifests(v: ValidationRunner, expected_version: str) -> None:
    claude_path = REPO_ROOT / ".claude-plugin" / "plugin.json"
    if not claude_path.is_file():
        v.fail(".claude-plugin/plugin.json", "file not found")
    else:
        try:
            cdata = json.loads(claude_path.read_text(encoding="utf-8"))
            if not isinstance(cdata, dict):
                raise ValueError("root must be object")
            for req in ("name", "version", "description", "repository"):
                if not isinstance(cdata.get(req), str) or not cdata[req].strip():
                    raise ValueError(f"missing or empty field '{req}'")
            if cdata["version"] != expected_version:
                raise ValueError(f"version mismatch: {cdata['version']} != {expected_version}")
            v.ok(".claude-plugin/plugin.json")
        except Exception as exc:
            v.fail(".claude-plugin/plugin.json", str(exc))

    codex_path = REPO_ROOT / ".codex-plugin" / "plugin.json"
    if not codex_path.is_file():
        v.fail(".codex-plugin/plugin.json", "file not found")
    else:
        try:
            xdata = json.loads(codex_path.read_text(encoding="utf-8"))
            if not isinstance(xdata, dict):
                raise ValueError("root must be object")
            for req in ("name", "version", "description", "skills", "repository"):
                if not isinstance(xdata.get(req), str) or not xdata[req].strip():
                    raise ValueError(f"missing or empty field '{req}'")
            if xdata["version"] != expected_version:
                raise ValueError(f"version mismatch: {xdata['version']} != {expected_version}")
            skills_rel = (REPO_ROOT / xdata["skills"]).resolve()
            if not skills_rel.is_dir():
                raise ValueError(f"skills path does not exist: {xdata['skills']}")
            iface = xdata.get("interface")
            if not isinstance(iface, dict) or not iface.get("displayName") or not iface.get("shortDescription"):
                raise ValueError("interface.displayName and interface.shortDescription are required")
            v.ok(".codex-plugin/plugin.json")
        except Exception as exc:
            v.fail(".codex-plugin/plugin.json", str(exc))


def validate_honest_scope_claims(v: ValidationRunner) -> None:
    """Ensure manifests, skills, and agents honestly state the 10+1+4 breakdown."""
    targets = [
        REPO_ROOT / "plugin.json",
        REPO_ROOT / ".claude-plugin" / "plugin.json",
        REPO_ROOT / ".codex-plugin" / "plugin.json",
        REPO_ROOT / "pyproject.toml",
        REPO_ROOT / "skills" / "claude-code-delegate" / "SKILL.md",
        REPO_ROOT / "skills" / "dialectic-goal-loop" / "SKILL.md",
        REPO_ROOT / "agents" / "delphi.md",
        REPO_ROOT / "agents" / "dialectic.md",
    ]
    must_have_breakdown = {
        REPO_ROOT / "plugin.json",
        REPO_ROOT / ".claude-plugin" / "plugin.json",
        REPO_ROOT / ".codex-plugin" / "plugin.json",
        REPO_ROOT / "pyproject.toml",
        REPO_ROOT / "skills" / "claude-code-delegate" / "SKILL.md",
        REPO_ROOT / "agents" / "delphi.md",
    }
    issues: list[str] = []
    for path in targets:
        if not path.is_file():
            continue
        text = path.read_text(encoding="utf-8")
        rel = str(path.relative_to(REPO_ROOT))
        if OVERCLAIM_PATTERN.search(text):
            issues.append(f"{rel}: contains overbroad 'all 15 deterministic...' claim")
        if path in must_have_breakdown and not _has_honest_10_1_4_breakdown(text):
            issues.append(f"{rel}: missing honest 10+1+4 framework breakdown (10 CLI-runnable + 1 RCF + 4 specs)")
    if issues:
        v.fail("honest scope claims (10+1+4)", "; ".join(issues))
        return
    v.ok("honest scope claims (all manifests, skills, and agents aligned to 10+1+4)")


def validate_pyproject(v: ValidationRunner, expected_version: str) -> None:
    path = REPO_ROOT / "pyproject.toml"
    if not path.is_file():
        v.fail("pyproject.toml", "file not found")
        return
    raw = path.read_text(encoding="utf-8")
    if tomllib is not None:
        try:
            data = tomllib.loads(raw)
        except Exception as exc:
            v.fail("pyproject.toml", f"invalid TOML: {exc}")
            return
        project = data.get("project")
        if not isinstance(project, dict):
            v.fail("pyproject.toml", "missing [project] table")
            return
        if project.get("name") != "dialectic-delphi-suite":
            v.fail("pyproject.toml", f"unexpected project.name: {project.get('name')!r}")
            return
        if project.get("version") != expected_version:
            v.fail("pyproject.toml", f"version mismatch: {project.get('version')} != {expected_version}")
            return
        if project.get("requires-python") != ">=3.10":
            v.fail("pyproject.toml", f"expected requires-python='>=3.10', got {project.get('requires-python')!r}")
            return
        deps = project.get("dependencies", None)
        if deps != []:
            v.fail("pyproject.toml", f"zero external dependencies required, got {deps!r}")
            return
        scripts = project.get("scripts", {})
        if not isinstance(scripts, dict) or scripts.get("dsuite") != "dsuite.cli:main":
            v.fail("pyproject.toml", f"expected script dsuite='dsuite.cli:main', got {scripts!r}")
            return
        urls = project.get("urls", {})
        if not isinstance(urls, dict) or not urls.get("Repository"):
            v.fail("pyproject.toml", "missing [project.urls] Repository entry")
            return
        pkg_data = data.get("tool", {}).get("setuptools", {}).get("package-data", {}).get("dsuite", [])
        if "methods/*.json" not in pkg_data or "schemas/*.json" not in pkg_data:
            v.fail("pyproject.toml", f"package-data.dsuite must include methods/*.json and schemas/*.json, got {pkg_data!r}")
            return
        v.ok("pyproject.toml (tomllib verified, Python >=3.10, zero external deps, packaged schemas)")
    else:
        checks = [
            ('name = "dialectic-delphi-suite"', "project name"),
            (f'version = "{expected_version}"', "project version"),
            ('requires-python = ">=3.10"', "requires-python"),
            ("dependencies = []", "zero external dependencies"),
            ('dsuite = "dsuite.cli:main"', "dsuite console script"),
            ("schemas/*.json", "packaged schemas package-data"),
            ("Repository =", "[project.urls] Repository"),
        ]
        missing = [desc for needle, desc in checks if needle not in raw]
        if missing:
            v.fail("pyproject.toml", f"missing expected entries (Py3.10 fallback): {missing}")
            return
        v.ok("pyproject.toml (Python 3.10 structural verification)")


def validate_schemas(v: ValidationRunner) -> None:
    if (REPO_ROOT / "schemas").exists():
        v.fail("src/dsuite/schemas/", "stale root schemas/ directory still exists; canonical schemas must live only in src/dsuite/schemas/")
        return

    schemas_dir = REPO_ROOT / "src" / "dsuite" / "schemas"
    if not schemas_dir.is_dir():
        v.fail("src/dsuite/schemas/", "packaged schemas directory not found")
        return

    found_names = {p.name for p in schemas_dir.glob("*.json")}
    missing = sorted(REQUIRED_SCHEMA_FILES - found_names)
    if missing:
        v.fail("src/dsuite/schemas/", f"missing required built-in schemas: {missing}")
        return

    bad: list[str] = []
    for name in sorted(found_names):
        f = schemas_dir / name
        try:
            obj = json.loads(f.read_text(encoding="utf-8"))
            if not isinstance(obj, dict):
                bad.append(f"{name}: root is not a JSON object")
        except Exception as exc:
            bad.append(f"{name}: {exc}")
    if bad:
        v.fail("src/dsuite/schemas/*.json", "; ".join(bad))
        return
    v.ok(f"src/dsuite/schemas/*.json (all {len(REQUIRED_SCHEMA_FILES)} required packaged schemas valid)")


def validate_catalog(v: ValidationRunner) -> None:
    cat_path = REPO_ROOT / "src" / "dsuite" / "methods" / "catalog.json"
    if not cat_path.is_file():
        v.fail("catalog.json", f"file not found at {cat_path}")
        return
    try:
        data = json.loads(cat_path.read_text(encoding="utf-8"))
    except Exception as exc:
        v.fail("catalog.json", f"invalid JSON: {exc}")
        return

    if isinstance(data, list):
        methods = data
    elif isinstance(data, dict):
        raw_methods = data.get("methods")
        if isinstance(raw_methods, list):
            methods = raw_methods
        elif isinstance(raw_methods, dict):
            methods = [{"id": k, **(val if isinstance(val, dict) else {})} for k, val in raw_methods.items()]
        else:
            v.fail("catalog.json", "expected top-level list or dict containing 'methods'")
            return
    else:
        v.fail("catalog.json", "unexpected JSON root type")
        return

    if len(methods) != 15:
        v.fail("catalog.json", f"expected exactly 15 methodologies, found {len(methods)}")
        return

    ids: set[str] = set()
    for idx, entry in enumerate(methods):
        if not isinstance(entry, dict):
            v.fail("catalog.json", f"entry #{idx} is not an object")
            return
        mid = str(entry.get("id") or entry.get("key") or entry.get("name") or "").strip()
        if not mid:
            v.fail("catalog.json", f"entry #{idx} missing id/name")
            return
        if mid in ids:
            v.fail("catalog.json", f"duplicate methodology id: {mid}")
            return
        ids.add(mid)
    v.ok("src/dsuite/methods/catalog.json (all 15 unique methodologies present)")


def validate_skills_and_agents(v: ValidationRunner) -> None:
    skills_dir = REPO_ROOT / "skills"
    if not skills_dir.is_dir():
        v.fail("skills/", "directory not found")
    else:
        found_skills = {p.name for p in skills_dir.iterdir() if p.is_dir()}
        if found_skills != EXPECTED_SKILLS:
            v.fail(
                "skills/ token hygiene",
                f"expected exactly {sorted(EXPECTED_SKILLS)}, found {sorted(found_skills)}",
            )
        else:
            for sname in sorted(EXPECTED_SKILLS):
                skill_md = skills_dir / sname / "SKILL.md"
                if not skill_md.is_file():
                    v.fail(f"skills/{sname}/SKILL.md", "file not found")
                    continue
                fm, body, err = parse_yaml_frontmatter(skill_md)
                if err or fm is None:
                    v.fail(f"skills/{sname}/SKILL.md", f"frontmatter error: {err}")
                    continue
                if fm.get("name") != sname:
                    v.fail(f"skills/{sname}/SKILL.md", f"frontmatter name {fm.get('name')!r} != {sname!r}")
                    continue
                if not isinstance(fm.get("description"), str) or len(fm["description"].strip()) < 20:
                    v.fail(f"skills/{sname}/SKILL.md", "frontmatter description too short or missing")
                    continue
                lower_body = body.lower()
                if "anti-trigger" not in lower_body and "do not use" not in lower_body:
                    v.fail(f"skills/{sname}/SKILL.md", "missing explicit Anti-Triggers section")
                    continue
                if f"dsuite skills get {sname}" not in body or "dsuite guide" not in body:
                    v.fail(
                        f"skills/{sname}/SKILL.md",
                        f"thin discovery stub must reference 'dsuite skills get {sname}' and 'dsuite guide'",
                    )
                    continue
                line_count = len(skill_md.read_text(encoding="utf-8").splitlines())
                if line_count > MAX_THIN_SKILL_LINES:
                    v.fail(
                        f"skills/{sname}/SKILL.md",
                        f"thin stub exceeds {MAX_THIN_SKILL_LINES} lines ({line_count} lines)",
                    )
                    continue
                v.ok(f"skills/{sname}/SKILL.md (thin stub {line_count}L, frontmatter + anti-triggers + dynamic guide)")

    agents_dir = REPO_ROOT / "agents"
    if not agents_dir.is_dir():
        v.fail("agents/", "directory not found")
    else:
        found_agents = {p.stem for p in agents_dir.glob("*.md")}
        if found_agents != EXPECTED_AGENTS:
            v.fail(
                "agents/ token hygiene",
                f"expected exactly {sorted(EXPECTED_AGENTS)}, found {sorted(found_agents)}",
            )
        else:
            for aname in sorted(EXPECTED_AGENTS):
                agent_md = agents_dir / f"{aname}.md"
                fm, body, err = parse_yaml_frontmatter(agent_md)
                if err or fm is None:
                    v.fail(f"agents/{aname}.md", f"frontmatter error: {err}")
                    continue
                if fm.get("name") != aname:
                    v.fail(f"agents/{aname}.md", f"frontmatter name {fm.get('name')!r} != {aname!r}")
                    continue
                if not isinstance(fm.get("description"), str) or len(fm["description"].strip()) < 15:
                    v.fail(f"agents/{aname}.md", "frontmatter description too short or missing")
                    continue
                if not isinstance(fm.get("mainAgent"), bool) or not isinstance(fm.get("subagent"), bool):
                    v.fail(f"agents/{aname}.md", "mainAgent and subagent boolean fields are required")
                    continue
                v.ok(f"agents/{aname}.md (valid frontmatter)")


def validate_seats_examples_and_docs(v: ValidationRunner) -> None:
    seats_dir = REPO_ROOT / "seats"
    if not seats_dir.is_dir():
        v.fail("seats/*.md", "seats/ directory not found")
    else:
        existing_seat_names = {p.name.lower() for p in seats_dir.iterdir() if p.is_file()}
        forbidden_present = [name for name in FORBIDDEN_SEAT_FILES if name.lower() in existing_seat_names]
        if forbidden_present:
            v.fail(
                "seats/ case-safety",
                f"forbidden seat filename present (risks Claude Code CLAUDE.md auto-load): {forbidden_present}",
            )
        else:
            missing_seats = [
                name
                for name in EXPECTED_SEATS
                if not (seats_dir / name).is_file() or (seats_dir / name).stat().st_size == 0
            ]
            if missing_seats:
                v.fail("seats/*.md", f"missing or empty seat cards: {missing_seats}")
            else:
                v.ok(f"seats/*.md ({len(EXPECTED_SEATS)} seat cards incl. anthropic-claude.md & grok-cli.md; no seats/claude.md)")

    examples_dir = REPO_ROOT / "examples"
    if not examples_dir.is_dir():
        v.fail("examples/", "directory not found")
    else:
        missing_ex = [
            name
            for name in EXPECTED_EXAMPLES
            if not (examples_dir / name).is_file() or (examples_dir / name).stat().st_size == 0
        ]
        if missing_ex:
            v.fail("examples/", f"missing or empty example files: {missing_ex}")
        else:
            bad_ex: list[str] = []
            for name in EXPECTED_EXAMPLES:
                if name.endswith(".json"):
                    try:
                        obj = json.loads((examples_dir / name).read_text(encoding="utf-8"))
                        if not isinstance(obj, dict):
                            bad_ex.append(f"{name}: root must be JSON object")
                    except Exception as exc:
                        bad_ex.append(f"{name}: {exc}")
            if bad_ex:
                v.fail("examples/", "; ".join(bad_ex))
            else:
                v.ok(f"examples/ ({len(EXPECTED_EXAMPLES)} runnable example files valid)")

    required_docs = (
        "README.md",
        "README.ko.md",
        "VALIDATION.md",
        "CONTRIBUTING.md",
        "SECURITY.md",
        "CHANGELOG.md",
        "docs/orca-integration.md",
        "LICENSE",
        ".gitignore",
        ".github/workflows/ci.yml",
    )
    missing_docs = [
        rel for rel in required_docs if not (REPO_ROOT / rel).is_file() or (REPO_ROOT / rel).stat().st_size == 0
    ]
    if missing_docs:
        v.fail("repo docs/files", f"missing or empty: {missing_docs}")
    else:
        v.ok(f"repo docs & CI files ({len(required_docs)} files incl. CONTRIBUTING/SECURITY/CHANGELOG/orca-integration)")


def validate_no_pii_or_personal_paths(v: ValidationRunner) -> None:
    patterns = _build_forbidden_pii_patterns()
    hits: list[str] = []
    scanned = 0
    for path in sorted(REPO_ROOT.rglob("*")):
        if path.is_dir():
            continue
        rel_parts = path.relative_to(REPO_ROOT).parts
        if any(part in SKIP_DIR_NAMES or part.endswith(".egg-info") for part in rel_parts):
            continue
        if path.suffix.lower() in BINARY_SUFFIXES:
            continue
        scanned += 1
        try:
            text = path.read_text(encoding="utf-8", errors="ignore")
        except Exception:
            continue
        for label, pattern in patterns:
            for match in pattern.finditer(text):
                line_no = text.count("\n", 0, match.start()) + 1
                hits.append(f"{path.relative_to(REPO_ROOT)}:{line_no} ({label})")
                break
    if hits:
        v.fail("PII / personal-path hygiene", f"forbidden matches found: {hits[:10]}")
        return
    v.ok(f"PII / personal-path hygiene ({scanned} repo files clean, zero personal home paths)")


def validate_python_compile(v: ValidationRunner) -> None:
    missing_core = [rel for rel in REQUIRED_CORE_MODULES if not (REPO_ROOT / rel).is_file()]
    if missing_core:
        v.fail("required core modules", f"missing required modules: {missing_core}")
        return

    src_root = REPO_ROOT / "src" / "dsuite"
    if not src_root.is_dir():
        v.fail("src/dsuite/", "package directory not found")
        return
    py_files = sorted(src_root.rglob("*.py"))
    if not py_files:
        v.fail("src/dsuite/", "no Python source files found")
        return
    scripts_py = sorted((REPO_ROOT / "scripts").glob("*.py"))
    all_files = py_files + scripts_py
    compile_errors: list[str] = []
    with tempfile.TemporaryDirectory(prefix="dsuite_validate_pyc_") as tmp:
        tmp_dir = Path(tmp)
        for idx, py_file in enumerate(all_files):
            try:
                py_compile.compile(str(py_file), cfile=str(tmp_dir / f"m{idx}.pyc"), doraise=True)
            except py_compile.PyCompileError as exc:
                compile_errors.append(f"{py_file.relative_to(REPO_ROOT)}: {exc}")
    if compile_errors:
        v.fail("py_compile", "; ".join(compile_errors))
        return
    v.ok(f"py_compile ({len(py_files)} src/dsuite modules incl. grok_cli/guides/gates/demo + {len(scripts_py)} scripts clean)")


def main() -> int:
    print(f"Validating dialectic-delphi-suite at: {REPO_ROOT}")
    v = ValidationRunner()
    manifest = validate_antigravity_manifest(v)
    expected_version = str(manifest.get("version", "2.1.0")) if manifest else "2.1.0"
    validate_version_sync(v, expected_version)
    validate_multi_host_manifests(v, expected_version)
    validate_honest_scope_claims(v)
    validate_pyproject(v, expected_version)
    validate_schemas(v)
    validate_catalog(v)
    validate_skills_and_agents(v)
    validate_seats_examples_and_docs(v)
    validate_no_pii_or_personal_paths(v)
    validate_python_compile(v)

    print(f"\nSummary: {len(v.passed)} passed, {len(v.errors)} failed")
    return 0 if not v.errors else 1


if __name__ == "__main__":
    raise SystemExit(main())
