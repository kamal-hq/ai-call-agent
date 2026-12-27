# Design — AI Call Agent

## 1. Free-First to Production-Grade Provider Strategy

To make the agent immediately usable at **$0 cost** without sacrificing production capability, `app/llm.py` and `app/realtime.py` decouple telephony transport from intelligence providers:

- **Zero-Key Offline Mode (`LLM_PROVIDER=rule`):** Built-in intent + multi-turn slot-filling receptionist that dynamically reads live database services, `HH:MM` slots, persona, and FAQs to execute all 8 real tools against SQLite or `booking-engine`.
- **Free Local Open-Source LLM (`LLM_PROVIDER=ollama`):** Connects to local Ollama (`http://localhost:11434/v1`) using OpenAI-compatible function calling.
- **Free Cloud Tiers (`LLM_PROVIDER=groq` / `gemini`):** Connects to Groq LPU (`llama-3.3-70b-versatile` for ~250ms turn latency) or Google Gemini (`gemini-2.5-flash`) via `OpenAICompatibleLLM`.
- **Paid Industry-Grade (`LLM_PROVIDER=openai` & `REALTIME_PROVIDER=openai_realtime`):** Supports GPT-4o-mini / GPT-4o over TwiML `<Gather bargeIn="true">` OR sub-second bidirectional `g711_ulaw` audio streaming over Twilio Media Streams (`/ws/twilio-media`) with `server_vad` interruption handling.

## 2. Dual-Mode Appointment Engine (`app/booking_adapter.py`)

- **`BOOKING_MODE=local`:** Uses `local_services` and `local_appointments` in SQLite with capacity checks, duplicate detection, and `APT-100x` confirmation codes.
- **`BOOKING_MODE=booking_engine`:** Connects directly to the sibling Java `booking-engine` REST API (`/api/v1/state`, `/api/v1/sessions`, `/api/v1/members`, `/api/v1/reservations`, `/change`, `/cancel`), returning real `R0xx` reservation IDs.

## 3. Hybrid Voice Channels, Neural TTS & Adaptive Turn-Taking

- **Browser Voice Simulator (`web/` + `/simulator` + `/ws/browser-call`):** Combines Web Speech STT (with word-overlap deduplication, persistent prefix across Chrome recognizer restarts, **Auto Hands-Free** adaptive pause detection, and **Push-to-Talk** mode) with free server-side neural **`edge-tts` MP3 synthesis** (`POST /api/v1/tts`) and ranked browser `speechSynthesis` fallback so calls sound natural at `$0`.
- **TwiML Fallback (`/voice/incoming`, `/voice/respond`):** Uses `<Gather input="speech dtmf" bargeIn="true">` + `<Say>`, plus `<Dial>` for live human call transfer.
- **Twilio Media Streams (`/ws/twilio-media`):** Activated when `VOICE_MODE=stream` (or `?mode=stream`), emitting `<Connect><Stream>` TwiML and clearing playback buffers immediately when `input_audio_buffer.speech_started` fires.

## 4. Industry Templates & Schedule Customization

- Built-in SQLite schema supports custom bookable services (`/api/v1/services`), configurable `HH:MM` daily start slots (`schedule_slots` on `agent_profile`), and 1-click industry presets (`/api/v1/templates/{id}`: `wellness`, `dental`, `medical`, `agency`) across both FastAPI and the browser demo fallback.

## 5. Webhook & Reverse-Proxy Security (`app/security.py`)

- `verify_twilio_signature` validates `X-Twilio-Signature` against both the internal ASGI URL and `PUBLIC_BASE_URL` so ngrok and cloud TLS proxies validate cleanly when `VALIDATE_TWILIO_SIGNATURE=true`.
