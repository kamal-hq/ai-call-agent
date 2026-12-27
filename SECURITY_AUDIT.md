# Security & Compliance Audit — AI Call Agent (`VoxDesk`)

**Audit Date:** 2026-12-14  
**Branch:** `main` (public release — squashed clean root history)  
**Risk Rating Before Audit:** **HIGH** *(unauthenticated operator/outbound endpoints, runtime `.env` writes, unverified WebSocket upgrades, stored XSS in `/simulator`, no cost caps)*  
**Risk Rating After Audit Fixes:** **LOW** *(for local dev and single-operator deployments when Twilio + OpenAI console caps and production env vars are set)*

---

## 1. Executive Summary & Top 5 Actions Before Going Public

1. **Set Twilio & OpenAI Console Caps (Real Safety Net):** Enable Twilio Usage Triggers, turn off Auto-Recharge, lock Voice/Messaging Geographic Permissions to your country only, and create a project-scoped OpenAI key with a hard monthly budget limit (exact steps in Section 6).
2. **Generate a Strong `ADMIN_API_KEY`:** Use a 32+ byte random secret (e.g., `python -c "import secrets; print(secrets.token_urlsafe(32))"`) before setting `APP_ENV=production` or starting any public tunnel (`ngrok`/Cloudflare/VPS).
3. **Never Run a Tunnel Without Production Flags:** Startup now fails closed if `APP_ENV != development` or `PUBLIC_BASE_URL` is set without `VALIDATE_TWILIO_SIGNATURE=true`, `REQUIRE_HTTPS_WEBHOOKS=true`, `https://` `PUBLIC_BASE_URL`, and `TWILIO_AUTH_TOKEN`.
4. **Restrict `OUTBOUND_ALLOWLIST` to Numbers You Own / Consent:** Empty `OUTBOUND_ALLOWLIST` blocks all real outbound dialing. Only add E.164 numbers you own or have documented prior consent to call with an AI voice.
5. **Squash to One Clean Commit Before First Push:** When ready to publish to GitHub, squash `security-compliance-audit` onto `main` into a single initial commit without `memory.md`, `phase_talk.md`, `rule.md`, `data/*.db`, or `.env`.

---

## 2. Feature Map & Audit Scope

| Feature | Present? | Evidence | Audit Phase Status |
| :--- | :--- | :--- | :--- |
| User login / Operator auth | **Added (`ADMIN_API_KEY`)** | `app/security.py`, `app/routes_api.py`, `app/routes.py`, `app/simulator.py` | Phase 2 OAuth **Skipped** (no OAuth/cookies); Operator auth & rate limit **Ran** |
| Database | **Yes (own local SQLite)** | `app/database.py` (`data/call_agent.db`) | Phase 3 **Ran** (SQLite parameterization & retention); Supabase/RLS **Skipped** |
| File uploads / storage | **Removed** *(was `.env` write)* | `app/routes_api.py` (`set_key` removed) | Phase 1 & 4 **Ran** |
| Server-side API & WebSockets | **Yes** | `app/routes.py`, `app/routes_api.py`, `app/realtime.py`, `app/simulator.py` | Phase 4 + Voice Checks **Ran** |
| External URL fetching (SSRF) | **Yes** | `app/booking_adapter.py`, `app/llm.py` (`booking_engine_url`, `ollama_base_url`) | Phase 4 **Ran** |
| Third-party APIs | **Yes** | Twilio Voice/Media Streams/SMS, OpenAI/Groq/Gemini/Ollama | Phase 1, 4 & Voice Checks **Ran** |
| Payments | **No** | No payment SDKs or routes | **Skipped** |
| Analytics / non-essential cookies | **No** | No analytics/cookies; offline demo uses `localStorage` | Cookie banner **Skipped**; storage disclosed in Privacy modal |
| User / caller-generated content | **Yes** | Transcripts (`call_messages`), appointments, callbacks, `/simulator` | Phase 4 (XSS, injection) & Phase 5 (Compliance) **Ran** |

**Personal Data Flow Summary:**
- **Collected:** Caller & destination phone numbers, names, optional emails, appointment notes, callback reasons, and call/tool transcripts (`calls`, `call_messages`, `local_appointments`, `callback_requests`).
- **Stored:** Local SQLite (`data/call_agent.db`) on the server; offline browser demo fallback stores sample state in `localStorage` (`voxdesk_local_demo_state_v1`); session admin key lives only in `sessionStorage` / memory.
- **Third Parties:** Twilio (telephony audio, phone numbers, TwiML, optional SMS), active cloud LLM (`groq`/`gemini`/`openai` when selected), OpenAI Realtime (if `REALTIME_PROVIDER=openai_realtime`), and browser Web Speech API when using browser mic.

---

## 3. Findings Table

| ID | Severity | Location | Issue | Status | How to Verify |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **AUD-01** | **CRITICAL** | `app/routes_api.py`, `web/src/App.tsx` | Unauthenticated `/api/v1/providers/activate` accepted arbitrary `api_key` + `base_url` and wrote `.env` to disk, enabling key/transcript exfiltration if exposed. | **Fixed** | `test_b3_providers_activate_never_writes_env_and_rejects_keys_and_ssrf` (`pytest -q`) |
| **AUD-02** | **HIGH** | `app/routes_api.py`, `app/routes.py`, `app/simulator.py`, `app/security.py` | All control-plane routes, `/simulator`, `/ws/browser-call`, and real outbound calling were unauthenticated (`allow_origins=["*"]`). | **Fixed** | `test_b2_admin_auth_rate_limit_and_browser_ws_auth`, `test_b2_outbound_requires_auth_allowlist_and_caps` |
| **AUD-03** | **HIGH** | `app/routes.py`, `app/security.py`, `app/config.py` | `/ws/twilio-media` lacked `X-Twilio-Signature` validation; `VALIDATE_TWILIO_SIGNATURE` & HTTPS defaulted off even with `PUBLIC_BASE_URL`; proxy `Host` header could skew URL check. | **Fixed** | `test_b1_startup_refuses_unsafe_production_or_public_base_url`, `test_b1_https_and_public_base_url_webhook_and_ws_signatures` |
| **AUD-04** | **HIGH** | `app/outbound.py`, `app/agent.py`, `app/llm.py`, `app/realtime.py` | No outbound destination allowlist, hourly/daily dial caps, call duration limit, turn cap, or LLM token budget. | **Fixed** | `test_b2_outbound_requires_auth_allowlist_and_caps` (`OUTBOUND_ALLOWLIST`, `time_limit`, `429` caps) |
| **AUD-05** | **HIGH** | `app/simulator.py` | Stored XSS via `.innerHTML` interpolation of appointment/call fields in `/simulator`. | **Fixed** | `test_phase4_security_headers_and_simulator_xss_fixed` (DOM `createElement` + `textContent`) |
| **AUD-06** | **MEDIUM** | `app/tools.py`, `app/agent.py`, `app/llm.py` | Prompt-injection resilience needed explicit boundary, tool allowlist/cap, empty `lookup_appointments` guard, SMS pumping guard, and output key scrubbing. | **Fixed** | `test_check4_prompt_injection_tool_allowlist_and_secret_scrubbing` |
| **AUD-07** | **MEDIUM** | `app/booking_adapter.py`, `app/routes_api.py`, `app/security.py` | `booking_engine_url` / `ollama_base_url` lacked SSRF metadata/IP checks and leaked raw exception details. | **Fixed** | `test_b3_providers_activate_never_writes_env_and_rejects_keys_and_ssrf` |
| **AUD-08** | **MEDIUM** | `app/redaction.py`, `app/llm.py`, `app/realtime.py`, `app/tools.py` | Exception logs lacked phone/token masking. | **Fixed** | `test_check5_disclosure_privacy_purge_and_check6_redaction` |
| **AUD-09** | **MEDIUM** | `app/config.py`, `app/database.py`, `app/routes_api.py`, `web/src/components/LegalModal.tsx` | Missing AI/logging call disclosure, transcript retention purge, caller deletion endpoint, and Privacy Policy / Terms UI. | **Fixed** | `test_check5_disclosure_privacy_purge_and_check6_redaction`, UI modal in `LegalModal.tsx` |
| **AUD-10** | **LOW** | `.gitignore`, `.env.example`, `app/__init__.py`, `web/vercel.json`, `Dockerfile` | Unanchored `/data/*.db` and `.env` only (not `.env.*`), missing HTTP security headers / CSP, `npm install` in Dockerfile, running as root. | **Fixed** | `test_phase4_security_headers_and_simulator_xss_fixed` + `web/vercel.json` |
| **AUD-11** | **MANUAL** | Twilio & OpenAI Consoles | External billing/spend limits and geographic permissions cannot be enforced from repo code alone. | **Manual action** | Follow Section 6 checklists in Twilio & OpenAI consoles |

---

## 4. Secrets, History & SQL Parameterization Verification

- **Secrets Scan (Working Tree + Full Git History):** Verified clean across `main` (`b3f25dc`, `e03ed40`) and `security-compliance-audit`. Zero `.env` files or real credentials in working tree or git history; `.gitignore` now covers `.env`, `.env.*` (`!.env.example`), `.venv/`, `/data/*.db*`, `web/node_modules/`, and `web/dist/`.
- **SQL Parameterization Audit (`app/database.py`):** Inspected every `conn.execute(...)` and `conn.executescript(...)` call via AST walk. All values are passed via SQLite `?` parameter bindings; dynamic fragments (`assignments`, `fields`, `where_sql`, `placeholders`) are strictly built from hardcoded column allowlists or `", ".join("?" for _ in ...)` placeholders.

---

## 5. Audit Fix Integration

All security and compliance fixes (AUD-01 through AUD-10) were developed on `security-compliance-audit`, verified with the test suite and fresh-clone builds, merged into `main`, and squashed into the clean initial public release commit (excluding scratch files, `.env`, and runtime SQLite databases).

---

## 6. Manual Actions: One-Time Twilio & OpenAI Console Safety Limits

### A. Twilio Console (Click-by-Click)
1. **Disable / Cap Auto-Recharge & Enable Spend Alerts:**
   - Open **Twilio Console → Billing → Overview** (top-right).
   - Set **Auto-Recharge** to **OFF** (or keep balance low, e.g., $10–$20 prepaid test balance).
   - Under **Usage Triggers** (**Monitor → Alerts & Triggers → Usage Triggers → Create new Usage Trigger**):
     - Create Trigger 1: **Usage Category = All Usage**, **Trigger By = Total Price**, **Threshold = 5** (or preferred USD cap), **Recurring = Daily**, action **Email**.
     - Create Trigger 2: **Usage Category = Voice Minutes (Outbound)**, **Threshold = 60 minutes**, **Recurring = Daily**, action **Email**.
2. **Restrict Geographic Permissions (Voice & SMS):**
   - Open **Voice → Settings → Geo Permissions**: **Uncheck all countries** except the specific country you operate in (e.g., Pakistan `+92` or US/Canada if testing virtual numbers). Never leave international high-risk destinations enabled.
   - Open **Messaging → Settings → Geo Permissions**: **Uncheck all countries** except your test/target country (or disable Messaging completely if `ENABLE_SMS_CONFIRMATIONS=false`).
3. **Require HTTPS Webhooks & Enforce Webhook Signature:**
   - In **Phone Numbers → Manage → Active Numbers → [Your Number]**: verify **A Call Comes In** URL starts with `https://` and **Status Callback URL** starts with `https://`.
   - Before starting any public tunnel (`ngrok` / VPS), set in `.env`:
     ```env
     APP_ENV=production
     ADMIN_API_KEY=<32+ byte random string>
     PUBLIC_BASE_URL=https://<your-domain-or-ngrok-host>
     VALIDATE_TWILIO_SIGNATURE=true
     REQUIRE_HTTPS_WEBHOOKS=true
     OUTBOUND_ALLOWLIST=+92xxxxxxxxxx
     ```

### B. OpenAI / Cloud LLM Console (Click-by-Click)
1. **Create a Dedicated Project & Project-Scoped Key:**
   - Open **platform.openai.com → Settings → Projects → Create project** (e.g., `ai-call-agent-dev`).
   - Inside that project, go to **API Keys → Create new secret key** scoped strictly to this project with **Restricted** permissions (**Model capabilities: Write** only — no Admin/Billing permissions).
2. **Set Hard Monthly Project Budget & Email Alerts:**
   - Open **Settings → Project → Limits**:
     - Set **Monthly budget / Hard limit** (e.g., **$5** or **$10 / month**) so OpenAI stops requests automatically at the cap.
     - Set **Email notification threshold** (e.g., **50%** and **80%** of budget).
     - Lower project **Rate Limits (RPM / TPM)** if needed for single-line prototyping.
3. **Free-Tier Alternatives (Groq / Gemini / Ollama):**
   - **Groq (`console.groq.com`)** and **Google AI Studio (`aistudio.google.com`)**: create keys inside a dedicated project, keep billing disabled (free tier only) so unexpected spend is impossible, or run `ollama` (`LLM_PROVIDER=ollama`) / `rule` (`LLM_PROVIDER=rule`) for $0 offline operation.

---

## 7. Plain-Language Privacy & Legal Considerations by Country *(Not Legal Advice)*

- **AI Voice & Recording / Transcript Disclosure (Start of Call):** Default greetings now state that Ava is an **AI virtual assistant** and that calls and transcripts may be logged (`AI_DISCLOSURE_ENABLED=true`).
- **Outbound AI Calls Require Prior Consent:** In most jurisdictions, placing automated or AI-voiced outbound calls without the recipient's prior express consent violates telemarketing/robocall rules. Keep `OUTBOUND_ALLOWLIST` restricted strictly to phone numbers you own or have explicit documented consent to call.
- **Regional Summary:**
  - **United States:** Call recording depends on state law (**one-party consent** federal baseline vs **all-party / two-party consent** states such as CA, FL, IL, MA, PA, WA — announce recording/transcription before continuing). Under the **FCC TCPA ruling (2024)**, AI-generated voices on outbound calls count as "artificial or prerecorded voice" requiring **prior express consent** (and prior express written consent for marketing).
  - **EU & UK (GDPR / UK GDPR + EU AI Act):** Transcripts and phone numbers are personal data requiring a lawful basis (legitimate interest or consent), clear privacy notice, data minimization, and erasure rights (`DELETE /api/v1/privacy/caller-data` + `RETENTION_DAYS`). Under the **EU AI Act (Article 50)**, callers interacting with an AI system must be informed clearly that they are speaking with AI.
  - **Canada (PIPEDA & CRTC):** Generally requires meaningful notification/consent for recording and strict consent + caller ID rules under CRTC Unsolicited Telecommunications Rules for automated outbound calls.
  - **Pakistan (PECA / PTA):** Processing and retaining caller phone numbers and transcripts requires clear caller notice, lawful business purpose, safeguarding stored records against unauthorized access, and respecting PTA rules against unsolicited automated calls/SMS.

---

## 8. Shared-Database Notes & Pre-Push Squash Guide

- **Shared Database:** `N/A` — `ai-call-agent` uses its own standalone local SQLite database (`data/call_agent.db`) or in-memory SQLite during tests. (If `BOOKING_MODE=booking_engine` is enabled, it communicates over HTTP with `booking-engine`'s REST API rather than reading its files.)
- **Scratch Files (`memory.md`, `phase_talk.md`, `rule.md`) & First Push:** Per owner decision B4, scratch files remain locally while active development continues on `ai-call-agent`. **Before pushing to any remote repository for the first time**, merge/squash onto a clean orphan/root commit that excludes `memory.md`, `phase_talk.md`, `rule.md`, `data/`, and `.env`.

---

## 9. Verification & Fresh-Clone Build Results

- **Pytest Suite:** `.\.venv\Scripts\python.exe -m pytest -q` → **31 passed** (covers all core routes, neural `edge-tts` `/api/v1/tts`, Studio services/templates, LLM providers, WebSockets, Java `booking-engine` contract, Twilio HTTP & WS signatures, HTTPS enforcement, operator auth & rate limiting, outbound caps, SSRF/XSS/prompt-injection guards, redaction, and privacy purge).
- **Web Console Build:** `cd web && npm run build` (`tsc --noEmit && vite build`) → **Pass** (`dist/` built cleanly, `npm audit` = **0 vulnerabilities**).
- **Fresh-Clone Check:** Cloned into temp directory, `cd web && npm ci && npm run build` → **Pass**; `pytest -q` inside fresh clone → **31 passed**.

---

## 10. Pending Decisions & 30-Day Follow-Up

1. **Outbound Number Ownership & Country Policy:** Decide which exact E.164 phone numbers belong in `OUTBOUND_ALLOWLIST` and whether `OUTBOUND_ALLOWED_COUNTRY_CODES` (e.g., `+92`) should be set in `.env`.
2. **Real Voice Telephony Timing:** Decide when you are ready to run a live HTTPS tunnel (`ngrok` / domain) with `APP_ENV=production`, `VALIDATE_TWILIO_SIGNATURE=true`, and `REQUIRE_HTTPS_WEBHOOKS=true` after applying the Section 6 Twilio + OpenAI console caps.
3. **Browser Mic Improvement (Feature Work Next):** Decide whether to move onto the conversational/mic UX improvements on `ai-call-agent` (live STT/LLM latency, Turn Simulation clarity, voice playback polish) once you confirm the `frontend-showcase` asset proposal.
4. **Automatic Retention Scheduler (30-Day Follow-Up):** Right now `POST /api/v1/privacy/purge-expired` runs on operator trigger; if hosting continuously in production, add an automatic daily background cleanup task calling `db.purge_expired_data(settings.retention_days)`.
5. **Web `ADMIN_API_KEY` Cookie/JWT Upgrade (30-Day Follow-Up):** If multiple operators will use the web dashboard over HTTPS, replace the shared static `ADMIN_API_KEY` with per-operator login + `HttpOnly; Secure; SameSite=Strict` session cookies.
