# Sarathi Agent — Making a Legacy Transport Portal Agent-Ready

**Sarathi Agent** wraps an API-less, multi-step government-style transport portal (**Rajya Parivahan Sewa (Demo)**) with a typed **Model Context Protocol (MCP)** Playwright automation layer, **9 code-enforced guardrails**, a **reversible PII masking vault**, a **quantum-resistant (ML-DSA-65) hash-chained audit log**, and a **mobile-first, voice-first multilingual Citizen App**.

> **Prototype Disclaimer:** *Rajya Parivahan Sewa (Demo)* is a fictional demonstration prototype with synthetic data. It is not affiliated with any government agency.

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
EasyServiceforPeople/
  portal/            # Mock legacy portal (Flask + Jinja2 + SQLite portal.db + fpdf2 receipts)
  mcp_server/        # Official Python MCP SDK server + Playwright browser adapters + structured errors
  agent/             # FastAPI backend, LLM tool loop, 9 enforced guardrails, PII vault, PQ audit log
  citizen_app/       # Mobile-first PWA frontend (Web Speech API voice in/out, confirmation card, audit UI)
  eval/              # 12-task YAML suite, BASELINE vs OURS runner, results.json, report.html
  scripts/           # Windows .ps1 (primary) & .sh scripts: setup, reset_demo, run_all, gen_keys, tamper_demo, replay_demo
  tests/             # Automated test suites for Phases 1–6
  verify_audit.py    # Standalone offline audit chain & ML-DSA-65 signature verifier
  DEMO.md            # 4-minute live hackathon demo script
```

---

## Quickstart (Windows PowerShell)

1. **Create virtual environment, install dependencies, generate ML-DSA-65 keys, and seed databases:**
   ```powershell
   cd e:\EasyServiceforPeople
   .\scripts\setup.ps1
   .\.venv\Scripts\Activate.ps1
   ```
   *(This also installs Playwright Chromium. If Chromium was not installed yet, run `.\.venv\Scripts\python.exe -m playwright install chromium`.)*

2. **Configure `.env`:**
   - Open `.env` (copied from `.env.example` during setup).
   - Set `GEMINI_API_KEY=...` (recommended, `GEMINI_MODEL=gemini-2.5-flash`) or `ANTHROPIC_API_KEY=...`.
   - Leave API keys empty (or pass `-Replay`) to run in deterministic offline replay mode.

3. **Run both servers:**
   ```powershell
   .\scripts\run_all.ps1
   ```
   - **Citizen App:** http://127.0.0.1:8000
   - **Mock Legacy Portal:** http://127.0.0.1:8001
   - **Eval Report:** http://127.0.0.1:8000/eval-report

   Use `-Headed` (`.\scripts\run_all.ps1 -Headed`) during demos so the audience watches Chromium navigate the legacy portal live.

4. **Reset & reseed demo databases (< 1 second):**
   ```powershell
   .\scripts\reset_demo.ps1
   ```

---

## Test Accounts (Fictional Seed Data)

| Citizen | Vehicle Regn No | Chassis Last 5 | Demo OTP | Notable Seed Data |
|---|---|---|---|---|
| Ramesh Chandra Das (`CIT001`) | `OD02AB1234`, `OD02CD5678` | `54321`, `98765` | `123456` | `TAX-101` (Rs. 1,240 unpaid), `CHL-2026-001` (Rs. 1,000 pending), `DLAPP20260001` (DOB `1962-05-14`) |
| Sunita Mohanty (`CIT002`) | `OD05XY9012` | `11223` | `123456` | `TAX-103` (Rs. 4,800 unpaid), `CHL-2026-003` (Rs. 1,500 pending) |
| Harpreet Singh Gill (`CIT005`) | `PB10EF7711` | `44556` | `123456` | `TAX-107` (Rs. 14,500 unpaid — triggers > Rs. 10,000 guardrail cap!) |

---

## Key Design Decisions & Security Controls

### 1. Enforced Guardrails (`agent/guardrails.py`)
All 9 guardrails are enforced in Python router code rather than relying on LLM prompts:
- Read vs. write separation via `TOOL_REGISTRY` (`is_write`).
- Two-phase payments: `prepare_payment` performs a dry run up to the portal declaration page; `execute_payment` requires a server-minted, single-use confirmation token (`120s` TTL) issued only by `/confirm`.
- Hard per-transaction and per-session INR caps (`MAX_TXN_AMOUNT_INR=10000`, `MAX_SESSION_AMOUNT_INR=10000`).
- Citizen allowlist binding (`allowed_reg_nos`, `allowed_app_nos`).
- Reversible server-side PII masking vault (`agent/pii_vault.py`): masks reg numbers (`OD02AB****`), chassis suffixes (`[CHASSIS_1]`), DOB (`[DOB_1]`), phone numbers, names, and application IDs in logs, audit entries, and LLM prompts/tool results.
- Strict regex & calendar validation, sliding-window rate limiting (`30/min`), per-run step caps (`12`), untrusted portal data delimiting + prompt-injection stripping, and an instant `/abort` kill switch.

### 2. CAPTCHA Modes (`DEMO_CAPTCHA_MODE`)
- `solver` (default for automated tests & headless demos): enables the test-harness-only `/_demo/captcha_answer` plain-text endpoint so Playwright can read the distorted Pillow CAPTCHA challenge deterministically.
- `human`: disables `/_demo/captcha_answer` (returns `404`) and returns `CAPTCHA_HUMAN_REQUIRED` with the CAPTCHA image so the citizen can enter it directly.

### 3. Quantum-Resistant Audit Log (`agent/audit.py` & `agent/pq_crypto.py`)
- **Hash Chain + Merkle Checkpoints:** Every entry computes `entry_hash = SHA3-256(canonical_json(entry_fields) || prev_hash)` from a fixed genesis hash, with a signed SHA3-256 Merkle checkpoint written every `N=10` entries.
- **ML-DSA-65 (FIPS 204) Fallback on Windows:** `pq_crypto.py` attempts `liboqs-python` first and cleanly uses the pure-Python **`dilithium-py`** (`ML_DSA_65`) implementation on Windows without requiring native C builds.
- **Harvest-Now-Decrypt-Later & Honest Limitations:**
  - Long-lived government audit logs written today may be audited or challenged years from now when cryptographically relevant quantum computers could threaten classical RSA/ECDSA signatures; signing entries with **ML-DSA-65** provides **quantum-resistant integrity and tamper evidence** (`verify_audit.py`).
  - **Honest limit:** Digital signatures protect **integrity**, not **confidentiality/secrecy** (which is why raw PII is masked before logging). Transport secrecy against harvest-now-decrypt-later attacks requires hybrid post-quantum TLS key exchange (`X25519MLKEM768`) terminated at the deployment reverse proxy / edge layer (e.g., Caddy or Cloudflare).

---

## Verification, Offline Audit & Evaluation Commands

```powershell
# Run all automated test suites (Phases 1–6)
.\.venv\Scripts\python.exe tests\test_phase1_portal.py
.\.venv\Scripts\python.exe tests\test_phase2_mcp.py
.\.venv\Scripts\python.exe tests\test_phase3_guardrails.py
.\.venv\Scripts\python.exe tests\test_phase4_audit.py
.\.venv\Scripts\python.exe tests\test_phase5_backend.py
.\.venv\Scripts\python.exe tests\test_phase6_ui.py

# Run 12-task BASELINE vs OURS evaluation (writes eval/results.json & eval/report.html)
.\.venv\Scripts\python.exe -m eval.runner --mode replay

# Standalone offline audit verification & SQLite tamper demo
.\.venv\Scripts\python.exe verify_audit.py
.\.venv\Scripts\python.exe scripts\tamper_demo.py

# Offline stage replay fallback
.\scripts\replay_demo.ps1
```

---

## Deploying to Render (Backend + Portal) & Vercel (Frontend)

### 1. Deploy Backend + Legacy Portal on Render
1. Push this repository to GitHub (`https://github.com/BiswoFuturist369/Your_SARATHI`).
2. In **Render Dashboard** -> **New +** -> **Blueprint** (or **Web Service** -> **Docker**), select your `Your_SARATHI` repository.
   - `render.yaml` and `Dockerfile` are preconfigured to install Playwright Chromium, generate ML-DSA-65 keys, seed `portal.db`, run the internal Mock Portal on `127.0.0.1:8001`, and expose the FastAPI backend on `$PORT`.
3. Add environment variable `GEMINI_API_KEY` in Render (optional; without it, the backend runs in offline replay mode).
4. Once live, copy your Render URL (e.g. `https://your-sarathi-backend.onrender.com`) and verify `https://<your-render-url>/health`.

### 2. Deploy Citizen App on Vercel
1. In **Vercel Dashboard** -> **Add New Project**, import `BiswoFuturist369/Your_SARATHI`.
2. Leave Framework Preset as **Other** (root `vercel.json` routes `/` to `citizen_app/index.html` and static assets automatically).
3. Point the Citizen App to your Render backend in either of two ways:
   - **Recommended (permanent):** Edit `citizen_app/config.js`, set `window.SARATHI_API_BASE = "https://your-sarathi-backend.onrender.com";`, commit and push to GitHub (Vercel auto-redeploys).
   - **Instant test without editing code:** Open `https://<your-vercel-app>.vercel.app/?api=https://your-sarathi-backend.onrender.com`.

