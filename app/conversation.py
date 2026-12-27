"""Thread-safe per-call conversation history store."""

from __future__ import annotations

import threading


class ConversationStore:
    """Maintains rolling message histories keyed by CallSid."""

    def __init__(self, system_prompt: str, max_turns: int = 20) -> None:
        self._system_prompt = system_prompt
        self._max_turns = max_turns
        self._lock = threading.Lock()
        self._sessions: dict[str, list[dict[str, str]]] = {}

    @property
    def system_prompt(self) -> str:
        return self._system_prompt

    def append(self, call_sid: str, role: str, content: str) -> None:
        """Append a turn for call_sid and trim history to the most recent max_turns."""
        with self._lock:
            turns = self._sessions.setdefault(call_sid, [])
            turns.append({"role": role, "content": content})
            if len(turns) > self._max_turns:
                self._sessions[call_sid] = turns[-self._max_turns :]

    def history(self, call_sid: str, system_prompt_override: str | None = None) -> list[dict[str, str]]:
        """Return full message list with the system prompt first."""
        with self._lock:
            turns = list(self._sessions.get(call_sid, []))
        prompt = system_prompt_override if system_prompt_override is not None else self._system_prompt
        return [{"role": "system", "content": prompt}, *turns]

    def active_count(self) -> int:
        with self._lock:
            return len(self._sessions)

    def end(self, call_sid: str) -> None:
        """Discard stored conversation history for a finished call."""
        with self._lock:
            self._sessions.pop(call_sid, None)
