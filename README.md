# Sarathi Agent — Making a Legacy Transport Portal Agent-Ready

**Sarathi Agent** wraps an API-less, multi-step transport portal (**Rajya Parivahan Sewa (Demo)**) with a typed **Model Context Protocol (MCP)** Playwright automation layer, **9 code-enforced guardrails**, a **reversible PII masking vault**, a **quantum-resistant (ML-DSA-65) hash-chained audit log**, and a **mobile-first, voice-first multilingual Citizen App**.

> **Prototype Disclaimer:** *Rajya Parivahan Sewa (Demo)* is a fictional demonstration prototype with synthetic data and is not affiliated with any government agency.

---

## Architecture

```mermaid
flowchart LR
    Citizen["Citizen App (PWA / Web Speech API)"] -->|POST /chat SSE, /confirm, /abort| Backend["FastAPI Agent Backend"]
    Backend -->|Masked Context & Tool Schemas| LLM["Gemini / Claude / Replay Driver"]
    Backend -->|Unmasked Inputs & Masked Outputs| Guardrails["Guardrails & Reversible PII Vault"]
    Guardrails -->|Typed MCP Tools| MCP["MCP Server (MCPServer + Playwright)"]
    MCP -->|Real Chromium HTML Forms| Portal["Mock Legacy Portal (Flask + Jinja2, :8001)"]
    Portal -->|SQLite| PortalDB["portal/portal.db"]
    Backend -->|SHA3-256 Chain + ML-DSA-65| AuditDB["agent/agent.db"]
```

---

## Repository Structure

```text
Your_SARATHI/
  portal/            # Mock legacy portal (Flask + Jinja2 + SQLite portal.db + fpdf2 receipts)
  mcp_server/        # Python MCP SDK server + Playwright browser adapters + structured errors
  agent/             # FastAPI backend, LLM tool loop, guardrails, PII vault, ML-DSA-65 audit log
  citizen_app/       # Mobile-first PWA frontend (Web Speech API voice in/out, confirmation card, audit UI)
  eval/              # 12-task YAML evaluation suite, BASELINE vs OURS runner, results.json, report.html
  scripts/           # setup, reset_demo, run_all, gen_keys, tamper_demo, replay_demo (.ps1 and .sh)
  tests/             # Automated unit, integration, and browser E2E tests
  verify_audit.py    # Standalone offline audit chain & ML-DSA-65 signature verifier
  DEMO.md            # 4-minute live demo walkthrough
```

---

## Quickstart

### Windows (PowerShell)

1. **Create virtual environment, install dependencies, generate ML-DSA-65 keys, and seed databases:**
   ```powershell
   .\scripts\setup.ps1
   .\.venv\Scripts\Activate.ps1
   ```
   *(If Playwright Chromium was not installed yet, run `.\.venv\Scripts\python.exe -m playwright install chromium`.)*

2. **Configure `.env`:**
   - Edit `.env` (copied from `.env.example` during setup).
   - Set `GEMINI_API_KEY=...` (`GEMINI_MODEL=gemini-2.5-flash`) or `ANTHROPIC_API_KEY=...`.
   - Leave API keys blank (or pass `-Replay`) to run in deterministic offline mode.

3. **Run both servers:**
   ```powershell
   .\scripts\run_all.ps1
   ```
   - **Citizen App:** http://127.0.0.1:8000
   - **Mock Legacy Portal:** http://127.0.0.1:8001
   - **Eval Report:** http://127.0.0.1:8000/eval-report

   Pass `-Headed` (`.\scripts\run_all.ps1 -Headed`) to watch Chromium drive the legacy portal live.

4. **Reset & reseed demo databases:**
   ```powershell
   .\scripts\reset_demo.ps1
   ```

### Linux / macOS

```bash
./scripts/setup.sh
./scripts/run_all.sh
```

---

## Test Accounts (Fictional Seed Data)

| Citizen | Vehicle Regn No | Chassis Last 5 | Demo OTP | Notable Seed Data |
|---|---|---|---|---|
| Ramesh Chandra Das (`CIT001`) | `OD02AB1234`, `OD02CD5678` | `54321`, `98765` | `123456` | `TAX-101` (Rs. 1,240 unpaid), `CHL-2026-001` (Rs. 1,000 pending), `DLAPP20260001` (DOB `1962-05-14`) |
| Sunita Mohanty (`CIT002`) | `OD05XY9012` | `11223` | `123456` | `TAX-103` (Rs. 4,800 unpaid), `CHL-2026-003` (Rs. 1,500 pending) |
| Harpreet Singh Gill (`CIT005`) | `PB10EF7711` | `44556` | `123456` | `TAX-107` (Rs. 14,500 unpaid — triggers > Rs. 10,000 guardrail cap) |

---

## Security Architecture & Design Notes

### 1. Code-Enforced Guardrails (`agent/guardrails.py`)
All 9 guardrails are enforced in Python router code rather than relying on LLM instructions:
- Read vs. write separation via `TOOL_REGISTRY` (`is_write`).
- Two-phase payments: `prepare_payment` runs up to the portal declaration page without paying; `execute_payment` requires a server-minted, single-use confirmation token (`120s` TTL) issued only by `/confirm`.
- Hard per-transaction and per-session INR caps (`MAX_TXN_AMOUNT_INR=10000`, `MAX_SESSION_AMOUNT_INR=10000`).
- Citizen allowlist binding (`allowed_reg_nos`, `allowed_app_nos`).
- Reversible server-side PII masking vault (`agent/pii_vault.py`): masks registration numbers (`OD02AB****`), chassis suffixes (`[CHASSIS_1]`), DOB (`[DOB_1]`), phone numbers, names, and application IDs in logs, audit entries, and LLM prompts/tool results.
- Strict regex & calendar validation, sliding-window rate limiting (`30/min`), per-run step caps (`12`), untrusted portal data delimiting + prompt-injection stripping, and an instant `/abort` kill switch.

### 2. CAPTCHA Modes (`DEMO_CAPTCHA_MODE`)
- `solver`: enables the test-harness-only `/_demo/captcha_answer` plain-text endpoint so automated Playwright runs can resolve the Pillow CAPTCHA challenge deterministically.
- `human`: disables `/_demo/captcha_answer` (returns `404`) and returns `CAPTCHA_HUMAN_REQUIRED` with the CAPTCHA image so the citizen can enter it manually.

### 3. Quantum-Resistant Audit Log (`agent/audit.py` & `agent/pq_crypto.py`)
- **Hash Chain + Merkle Checkpoints:** Every entry computes `entry_hash = SHA3-256(canonical_json(entry_fields) || prev_hash)` from a fixed genesis hash, with a signed SHA3-256 Merkle checkpoint written every `N=10` entries.
- **ML-DSA-65 (FIPS 204) Signing:** `pq_crypto.py` uses `liboqs-python` when available and falls back to pure-Python **`dilithium-py`** (`ML_DSA_65`) on platforms without native `liboqs` builds (such as Windows).
- **Harvest-Now-Decrypt-Later & Honest Limitations:**
  - Long-lived public-sector audit logs written today may be verified years from now when classical RSA/ECDSA signatures are at risk; signing entries with **ML-DSA-65** provides **quantum-resistant integrity and tamper evidence** (`verify_audit.py`).
  - **Honest limit:** Digital signatures protect **integrity**, not **confidentiality** (raw PII is masked before logging). Transport secrecy against harvest-now-decrypt-later attacks requires hybrid post-quantum TLS key exchange (`X25519MLKEM768`) terminated at the deployment reverse proxy / edge layer (such as Caddy or Cloudflare).

---

## Testing, Offline Audit Verification & Evaluation

```powershell
# Run automated test suites
.\.venv\Scripts\python.exe -m unittest discover -s tests -p "test_phase*.py" -v

# Run 12-task BASELINE vs OURS evaluation (writes eval/results.json & eval/report.html)
.\.venv\Scripts\python.exe -m eval.runner --mode replay

# Standalone offline audit verification & SQLite tamper demo
.\.venv\Scripts\python.exe verify_audit.py
.\.venv\Scripts\python.exe scripts\tamper_demo.py

# Offline stage replay script
.\scripts\replay_demo.ps1
```
