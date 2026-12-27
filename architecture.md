# Architecture — AI Call Agent

`ai-call-agent` is a hybrid **FastAPI + WebSockets + Twilio Voice** AI Receptionist & Appointment Agent designed for $0 local/free-tier build-and-test workflows with drop-in upgrades to industry-grade speech-to-speech telephony.

```mermaid
flowchart TB
    subgraph Channels["Voice & Chat Channels"]
        PhoneGather["Twilio Voice (<Gather bargeIn='true'>)"]
        PhoneStream["Twilio Media Streams (/ws/twilio-media)"]
        BrowserSim["Browser Mic/Speaker Simulator (/simulator + /ws/browser-call)"]
        ConsoleUI["Web Call Console (web/ -> /api/v1/*)"]
    end

    subgraph Core["FastAPI Receptionist Engine (app/)"]
        Router["Voice & WebSocket Routers (routes.py, realtime.py)"]
        ControlAPI["REST Control Plane (/api/v1/* - routes_api.py)"]
        Agent["ReceptionistAgent (agent.py)"]
        TTS["Neural TTS (tts.py)\nedge-tts MP3 + LRU Cache"]
        LLM["Multi-Provider LLM Layer (llm.py)\nFree: rule | ollama | groq | gemini | echo\nPaid: openai + openai_realtime"]
        Tools["ToolExecutor (tools.py)\n8 Receptionist Actions"]
    end

    subgraph Storage["Persistence & Booking Backends"]
        SQLite["SQLite Store (database.py)\nProfile, Knowledge Base, Calls, Transcripts, Callbacks, Local Calendar"]
        BookingJava["Java booking-engine (/api/v1/*)\nLive Cross-Service Adapter (booking_adapter.py)"]
    end

    PhoneGather --> Router
    PhoneStream --> Router
    BrowserSim --> Router
    ConsoleUI --> ControlAPI

    Router --> Agent
    ControlAPI --> Agent
    ControlAPI --> TTS
    ControlAPI --> SQLite
    Agent --> LLM
    LLM --> Tools
    Agent --> SQLite
    Tools --> SQLite
    Tools --> BookingJava
```

## Module Breakdown

- **`app/__init__.py` (`create_app`)**: FastAPI application factory wiring `Settings`, `AgentDatabase`, `ConversationStore`, `BookingAdapter`, `ToolExecutor`, `ReceptionistAgent`, CORS, routers, `/simulator`, and static `web/dist` hosting.
- **`app/config.py` (`Settings`)**: Environment-driven settings supporting free (`rule`, `echo`, `ollama`, `groq`, `gemini`) and paid (`openai`, `openai_realtime`) backends plus `local` or `booking_engine` appointment modes.
- **`app/database.py` (`AgentDatabase`)**: Thread-safe SQLite repository storing receptionist persona, custom `schedule_slots`, services CRUD (`local_services`), 4 industry templates (`BUSINESS_TEMPLATES`), FAQ knowledge base, persistent call logs, turn-by-turn transcripts + tool audit logs, callback tickets, and a standalone appointment calendar.
- **`app/tts.py` (`synthesize_speech_mp3`, `resolve_neural_voice`)**: Free neural MP3 speech synthesis backed by `edge-tts` with an in-memory bounded LRU cache (32 entries) and clean fallback to browser speech synthesis when unavailable.
- **`app/booking_adapter.py` (`BookingAdapter`)**: Unified scheduling adapter supporting built-in SQLite appointments (`BOOKING_MODE=local`) or live HTTP integration with `booking-engine` (`BOOKING_MODE=booking_engine`).
- **`app/tools.py` (`TOOL_SCHEMAS`, `ToolExecutor`)**: Function-calling schemas and execution handlers for `search_knowledge_base`, `check_availability`, `book_appointment`, `lookup_appointments`, `reschedule_appointment`, `cancel_appointment`, `take_message_or_callback`, and `request_human_transfer`.
- **`app/llm.py` (`RuleReceptionistLLM`, `OpenAICompatibleLLM`, `OpenAILLM`, `EchoLLM`, `build_llm`)**: Pluggable conversational and tool-calling brain that reads live database services, slots, and persona dynamically in `rule` mode.
- **`app/agent.py` (`ReceptionistAgent`)**: Coordinates rolling dialogue history, SQLite call lifecycle, end-phrase detection, and tool directives.
- **`app/realtime.py` (`handle_twilio_media_stream`)**: Bidirectional Twilio Media Streams (`g711_ulaw`) bridge supporting offline `mock` verification and sub-second `openai_realtime` speech-to-speech with `server_vad` barge-in (`clear`).
- **`app/routes.py` & `app/routes_api.py`**: Twilio webhooks (`/voice/incoming`, `/voice`, `/voice/respond`, `/voice/status`), WebSockets (`/ws/twilio-media`, `/ws/browser-call`), `/health`, and `/api/v1/*` management endpoints.
- **`app/simulator.py`**: Self-contained zero-cost Browser Web Speech Mic & Speaker Call Simulator at `/simulator`.
