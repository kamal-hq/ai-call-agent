# Legacy Prototype Notes

This project replaces an early prototype built in January–February 2025, which consisted of three standalone scripts:

- A minimal Flask `/voice` webhook returning a static `<Say>` TwiML placeholder from `SpeechResult` or `Digits`.
- A standalone Twilio REST API script for placing an outbound test call to a demo XML URL.
- A console OpenAI ChatCompletion stub returning a placeholder string.

## What Changed in the Reboot

- **Modular Flask Application:** Replaced single-file scripts with an application factory (`create_app`), Blueprint routing (`/voice/incoming`, `/voice/respond`, `/voice/status`, `/health`), and backward compatibility on `/voice`.
- **Multi-Turn Conversation Loop:** Added thread-safe per-`CallSid` rolling context (`ConversationStore`) and TwiML `<Gather>` loops with graceful hangup detection.
- **Pluggable LLM Layer:** Separated `EchoLLM` (zero-dependency offline testing) and `OpenAILLM` behind a common `LLMClient` protocol.
- **Security & Configuration Hygiene:** Moved all credentials and runtime settings out of source files into `.env` (via `python-dotenv`, ignored by Git) and added optional `X-Twilio-Signature` validation (`RequestValidator`).
