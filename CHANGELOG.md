# Changelog

All notable changes to `dialectic-delphi-suite` (`dsuite`) are documented in this file.

## [2.1.0] - 2026-12-28

### Added
- **Official Native xAI Grok CLI Adapter (`src/dsuite/providers/grok_cli.py`, `seats/grok-cli.md`):** Live-verified on Windows 11 (`grok 1.0.116`, WinGet `xAI.GrokBuild`, observed `grok-4.7-build`) with `GROK_HOME` isolation, `GROK_DISABLE_API_KEY_AUTH=1`, 13 cross-vendor scan disables, native `--json-schema` (`structuredOutput`), exact `--disallowed-tools` (`write`), WinGet auto-discovery, Cursor `grok-build.cmd` shim rejection, and `--profile grok_native` + `examples/panel_spec_grok_native.json`.
- **Zero-Subscription 5-Second Offline Showcase (`dsuite demo`):** Runs realistic canned Blind Delphi (3 simulated seats + neutral Chair) + Pre-mortem -> Official AIAG-VDA 2019 FMEA in strict mock-only mode and generates offline `report.html` files with zero CLI logins required.
- **Version-Matched Progressive Guides (`dsuite guide [topic]`, `dsuite skills get <skill>`):** 15 plain-text operational guides stamped with `dsuite.__version__` paired with Orca-style thin `SKILL.md` discovery stubs (<= 80 lines).
- **CLI-Enforced Human Decision Gates (`--gate` / `dsuite gate {list,show,approve,reject}` + `--resume`):** Pauses multi-stage pipelines (`premortem-to-fmea`, `delphi-to-dialectic`) after Stage 1 with pre-Stage-1 durability, Stage 1 SHA-256 & Stage 2 config-hash binding, append-only `decision_history`, and Stage 2 note forwarding.
- **4th-Host Orca (`stablyai/orca`) Documentation (`docs/orca-integration.md`)** and runnable **`examples/`** (`panel_spec.json`, `panel_spec_grok_native.json`, `ahp_spec.json`, `sample_plan.md`) plus standard OSS files (`CONTRIBUTING.md`, `SECURITY.md`, `CHANGELOG.md`).

### Changed & Hardened (Pre-Release & Round-2 Security, Math & Packaging Audits)
- **Packaged Schemas (`src/dsuite/schemas/*.json`):** Moved all 14 JSON schemas into the Python package (`dsuite.SCHEMAS_DIR` unified with `get_schemas_dir()`) so wheel installs work from any directory and CWD files cannot shadow built-in schemas; strict `NaN`/`Infinity` and truncated-JSON rejection in `core/schemas.py`.
- **Official AIAG-VDA 2019 1st Edition FMEA AP Table:** Implemented the complete 100-band (1,000-cell: `H=318`, `M=214`, `L=468`) official Action Priority table, strict `bool`/`float` rejection, canonical ID + semantic name compatibility validation (`fmea_names_compatible`), shuffled seed presentation, and Stage 0 standalone identification.
- **Math Engine & Router Precision:** Exact tie-corrected Kendall's W + operator-preserving normalization (`ngt.py`), SI case-preserving units & monotonic clamp projection (`idea.py`), unrounded float64 eigenvector ranking & convergence checks (`ahp.py`), iterative Tarjan SCC + bounded DFS + operator-preserving nodes + `#quot;` Mermaid escaping (`soda.py`), non-destructive bilingual speaker scrubbing preserving generic engineering terms (`delphi_stats.py`), security-cap-exempt `triage.py`, per-dimension `min_samples >= 3` RCF (`ledger.py`), and fixed `router.py` overlap & pricing vocabulary.
- **Security & Isolation Hardening:** Expanded `sanitizer.py` (mixed closed/unclosed PEM scanning, Hangul-adjacent keys, camelCase/space-containing JSON secrets, `--read-path` `.env`/secret pre-scan, `os.environ.get` false-positive exclusion), prefix/suffix env scrubbing (`isolation.py`), strict `--read-path` support checks, strict non-zero exit enforcement across all 5 CLI adapters, PII-stripped AAR metadata extraction, neutral default state root `~/.dsuite`, hash-suffixed Hangul-safe checkpoints, renamed `seats/claude.md` -> `seats/anthropic-claude.md`, and removed all personal paths/usernames from tracked files & `scripts/validate.py`.
- **CI Wheel Install Test (`.github/workflows/ci.yml`):** Added clean out-of-repo `pip install --no-deps .` verification (loading all 14 packaged schemas + `python -m dsuite --version` + `dsuite catalog`/`route`/`demo`) across Windows, Ubuntu, and macOS (Python 3.10 & 3.12).

## [2.0.0] - 2026-12-28

### Added
- Pure-stdlib Python 3.10+ `dsuite` package (`src/dsuite/`) with zero external dependencies and 7 deterministic math engines (`ahp`, `idea`, `ngt`, `fmea`, `soda`, `delphi_stats`, `triage`).
- 4-family clean-room provider architecture (`claude`, `codex`, `agy`, `cursor`, plus offline `ollama` and `mock`).
- 15-framework catalog (`catalog.json`) + 2-of-3 `router.py` + 10 runnable CLI methods + 1 RCF baseline calculator + 2 multi-stage pipelines + AAR -> RCF ledger + offline HTML report generator.
- Multi-host plugin manifests for Antigravity (`plugin.json`), Claude Code (`.claude-plugin/plugin.json`), and Codex (`.codex-plugin/plugin.json`).
