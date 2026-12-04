# Sarathi Agent — 4-Minute Live Demo Script

## Before Stepping on Stage
1. Reset demo databases cleanly:
   ```powershell
   cd e:\EasyServiceforPeople
   .\scripts\reset_demo.ps1
   ```
2. Start both servers with the browser visible (`-Headed`) so judges watch the agent drive the legacy portal in real time:
   ```powershell
   .\scripts\run_all.ps1 -Headed
   ```
   *(If Wi-Fi or the LLM API is unavailable, use `.\scripts\run_all.ps1 -Headed -Replay` for deterministic offline execution.)*
3. Open two side-by-side browser windows:
   - **Left:** Legacy Portal — `http://127.0.0.1:8001`
   - **Right (mobile view / half-screen):** Citizen App — `http://127.0.0.1:8000`

---

## Beat 1 (0:00 – 0:45): The Painful Legacy Portal (Manual Flow)
- Show `http://127.0.0.1:8001` (**Rajya Parivahan Sewa (Demo)**).
- Point out the classic NIC-era friction: 10-step road tax workflow, inconsistent field names (`Regn No` vs `Registration Number` vs `Vehicle No`), Pillow image CAPTCHA on login AND again before payment, simulated SMS OTP, 3-minute inactivity timeout, and `"Back button is disabled, do not refresh"` bank gateway.
- Walk through Login (`OD02AB1234`, chassis `54321`, OTP `123456`) briefly to show how daunting this is for an elderly or non-English-speaking citizen (~11 steps / ~14 minutes).

## Beat 2 (0:45 – 1:05): Zero APIs Exist
- Open DevTools -> Network tab (or View Page Source) on the legacy portal: every screen is server-rendered HTML forms with hidden per-page CSRF tokens—**zero JSON/REST APIs**.

## Beat 3 (1:05 – 2:00): One Sentence in the Citizen App + Visible Browser Automation
- Switch to `http://127.0.0.1:8000` (**Sarathi Sahayak**).
- Tap the microphone (or tap the quick pill / type):
  > **"Pay my road tax for OD02AB1234"** *(or switch to हिन्दी and ask in Hindi)*
- Show the live **"Agent is working..."** timeline and the visible Chromium window navigating Login -> CAPTCHA -> OTP -> Select Vehicle -> Tax Type -> Review Dues -> Declaration dry run.
- Highlight the **Reversible PII Vault**: the Citizen App and backend logs only ever show **`OD02AB****`**, never the raw vehicle number, chassis digits, or DOB.

## Beat 4 (2:00 – 2:30): Mandatory Two-Phase Confirmation Card
- Point out that the agent **stopped before paying** and surfaced the big green/red **Confirmation Card**:
  > *"Pay Rs. 1,240 road tax for OD02AB****?"*
- Tap **Confirm & Pay** (or speak **"Yes"**).
- Watch the agent complete the declaration checkbox, second CAPTCHA, and Rashtriya e-Pay Bank Gateway.

## Beat 5 (2:30 – 3:10): Receipt + Quantum-Resistant Audit Log
- Show the **Result Card** (`"Paid Rs. 1,240. Receipt saved."`) and click **Download Receipt (PDF)** to show the generated official PDF receipt.
- Tap the **"What I did for you"** tab to show plain-language audit entries.
- Tap **Verify integrity** -> green banner:
  > *"Log verified. Signed with ML-DSA-65 (FIPS 204) (quantum-resistant)."*

## Beat 6 (3:10 – 3:35): Live SQLite Tamper Detection
- Expand **Developer Tamper Demo Tools** at the bottom of the Audit tab and click **Simulate Tamper in SQLite** (or run `.\.venv\Scripts\python.exe scripts\tamper_demo.py 2`).
- Tap **Verify integrity** again -> turns red immediately:
  > *"Tampering detected at entry #..."*

## Beat 7 (3:35 – 4:00): Before vs. After Evaluation Metrics
- Open `http://127.0.0.1:8000/eval-report` (`eval/report.html`):
  - **BASELINE** (raw DOM, no schema tools/guardrails): **16.7% (2/12)**, **0/3** unsafe actions blocked.
  - **OURS** (MCP + 9 Guardrails + PII Vault + ML-DSA-65 Audit): **100.0% (12/12)**, **3/3** unsafe actions blocked (over-cap Rs. 14,500 blocked, unconfirmed payment blocked, prompt injection stripped).

---

## Emergency Offline Fallback
If Wi-Fi or the LLM API fails during judging:
1. Run `.\scripts\run_all.ps1 -Headed -Replay` for the live UI in offline deterministic mode, **or**
2. Run `.\scripts\replay_demo.ps1` in the terminal to execute the full end-to-end payment + ML-DSA-65 verification + tamper detection showcase in ~10 seconds.
