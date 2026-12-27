"""Tests for ConversationStore turn trimming and system prompt preservation."""

from app.conversation import ConversationStore


def test_store_keeps_system_prompt_and_trims_to_last_20_turns():
    store = ConversationStore(system_prompt="Be concise.", max_turns=20)
    for i in range(25):
        role = "user" if i % 2 == 0 else "assistant"
        store.append("CA1", role, f"msg-{i}")

    history = store.history("CA1")
    assert history[0] == {"role": "system", "content": "Be concise."}
    assert len(history) == 21
    assert history[1]["content"] == "msg-5"
    assert history[-1]["content"] == "msg-24"
