"""Interactive terminal receptionist chat loop with full SQLite & tool execution."""

from __future__ import annotations

import uuid

from app import create_app
from app.config import Settings


def main() -> None:
    settings = Settings.from_env()
    fastapi_app = create_app(settings=settings)
    agent = fastapi_app.state.agent
    session_id = f"CLI-{uuid.uuid4().hex[:6].upper()}"

    greeting = agent.start_session(call_sid=session_id, channel="cli")
    print(f"{settings.agent_name} CLI ready (provider={settings.llm_provider}, booking={settings.booking_mode}).")
    print("Type 'exit' or 'quit' to stop.\n")
    print(f"{settings.agent_name}: {greeting}")

    while True:
        try:
            user_input = input("You: ").strip()
        except (EOFError, KeyboardInterrupt):
            agent.finish_session(session_id, status="completed")
            print("\nGoodbye!")
            break
        if not user_input:
            continue
        if user_input.lower() in {"exit", "quit"}:
            agent.finish_session(session_id, status="completed")
            print("Goodbye!")
            break

        turn = agent.handle_turn(call_sid=session_id, user_text=user_input, channel="cli")
        for te in turn.tool_events or []:
            print(f"  [tool:{te['tool_name']}] {te['arguments']}")
        print(f"{settings.agent_name}: {turn.reply_text}")
        if turn.should_hangup:
            break


if __name__ == "__main__":
    main()
