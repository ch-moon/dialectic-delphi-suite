# Seat Card: Cursor CLI / xAI Grok 4.7 (`cursor-agent`)

Live-verified provider reference for **Pool 4A (Cursor / X Premium subscription)** on Windows 11, supplying the default **xAI Grok 4.7** anti-consensus axis (plus optional auxiliary orthogonal models).

> **Native xAI CLI Alternative:** If you have installed the official xAI Rust CLI (`x.ai/cli` / `grok.exe`), see **[`seats/grok-cli.md`](grok-cli.md)** for the live-verified native `grok` seat (`--profile grok_native`). `cursor` remains the default xAI seat whenever native `grok` is not requested or installed.

## 1. Verified Binary & Auto-Discovery

- **Live-verified version:** `2026.12.10-bbb5732` (direct `node.exe` + `index.js`, avoiding `.cmd` shell quoting bugs on Windows)
- **Auto-discovery order (`cursor_cli.py`):**
  1. Highest version folder under `%LOCALAPPDATA%\cursor-agent\versions\<ver>\` containing `node.exe` + `index.js`
  2. `PATH` lookup (`agent` / `cursor-agent`)
- **Primary models:**
  - `grok-4.7-high` (256K) — default Contrarian / Low-Filter Red Team (`standard`)
  - `grok-4.7-xhigh` — deep adversarial challenge (`deep`)
  - `grok-4.7-low` — fast smoke / preflight checks
- **Optional auxiliary orthogonal models via same subscription:** `muse-spark-1.3` (Meta, 1M), `composer-2.5` (Cursor), `kimi-k3-max` / `glm-5p3-max` (additional diverse model families for non-sensitive workloads).

## 2. Clean-Room Isolation Contract

Every call runs with BOTH an empty temporary workspace (`--workspace <iso_ws>`) AND an isolated temporary config directory (`CURSOR_CONFIG_DIR=<iso_cfg>`):

```text
node.exe index.js
  -p <prompt>
  --mode ask                          # strictly read-only: removes write & shell tools
  --trust                             # required for untrusted empty temp workspace (2026.12.10+)
  --sandbox disabled|enabled          # "disabled" on Windows (unsupported), "enabled" on macOS/Linux
  --workspace <iso_ws>
  --output-format json
  --model <model>
```

### Mandatory Environment Isolation (`CURSOR_CONFIG_DIR`)
- **`CURSOR_CONFIG_DIR=<iso_cfg>` is MANDATORY on every run** (`cursor_cli.py` validates that `config_dir` is NOT `~/.cursor` or any child path before directory creation).
- **Why:** Without an isolated config directory, invoking `cursor-agent --model <other_model>` mutates the user's personal `~/.cursor` config—clobbering their saved default model and polluting personal chat history.
- Strips `ANTIGRAVITY_*`, `CURSOR_API_KEY`, `XAI_API_KEY`, `GROK_*`, and all other vendor/cloud API keys.
- Enforces `DSUITE_GUEST=1` and fails loudly on any non-zero exit code.

## 3. Critical Live Traps & Security Invariants

| Trap / Invariant | Live-Verified Behavior (Windows 11) | Suite Guard |
| :--- | :--- | :--- |
| **Personal default model clobbering** | Calling `--model grok-4.7-low` without `CURSOR_CONFIG_DIR` overwrites the user's saved default model in `~/.cursor`. | `cursor_cli.py` ALWAYS creates an ephemeral `iso_cfg` temp directory and injects `CURSOR_CONFIG_DIR=<iso_cfg>`. Verified by `doctor --live` (`cursor_user_config_untouched: true`) that `~/.cursor/cli-config.json` and the user's pre-existing default model remain untouched byte-for-byte. |
| **Windows `--sandbox` vs Unix `--sandbox`** | On Windows 11 (`2026.12.10`), `--sandbox enabled` fails because OS-level sandboxing is Unix-only. | Auto-select `--sandbox disabled` on Windows (`os.name == "nt"`) and `--sandbox enabled` on POSIX, while ALWAYS enforcing `--mode ask`. |
| **Read-only enforcement verified adversarially** | Live adversarial probe instructed `grok-4.7-low` under `--mode ask --trust --sandbox disabled` to create `breach.txt`. Result: `rc=0`, `breach_exists=False`, `extra_files=[]` (`READONLY_OK`). | `--mode ask` is mandatory; `-f`, `--yolo`, and `--approve-mcps` are **strictly forbidden** and asserted absent in `test_isolation_security.py`. |
| **`--trust` requirement (`2026.12.10+`)** | Headless runs in an untrusted empty temp folder hang or refuse without `--trust`. | Safe when combined strictly with `--mode ask` + empty `iso_ws` + zero write/shell flags. |
| **`(NO ZDR)` Privacy Guard** | Some models exposed by Cursor (e.g., `claude-fable-5-2-*`) are tagged `no_zdr` (no Zero Data Retention guarantee). | `profiles.py` tracks explicit ZDR status (`known_zdr` / `no_zdr` / `unknown`); known `no_zdr` models are **blocked by default** unless the caller explicitly sets `allow_no_zdr=True` (`--allow-no-zdr`). |

## 4. Alignment Framing (xAI FAIF / Contrarian Axis)

xAI's Grok models are trained under a distinct alignment philosophy that emphasizes skepticism toward mainstream consensus.

- **Best-fit role in Decision Science Suite:** **Contrarian / Low-Filter Red Team** breaking synchronized conservatism across other frontier labs; Pre-mortem "uncomfortable truths" obituary; Dialectical Inquiry opposing strategy generator.
- **Known weakness & guard (`core/profiles.py`):** Higher citation/source hallucination risk when unconstrained. Every prompt MUST mandate **line-numbered citations from `evidence_bundle.md`** and `[HYPOTHESIS]` tagging for unverified assertions. **Never assign Grok as sole Lead Chair or ground-truth fact oracle.**
