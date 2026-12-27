"""Tests for multi-provider LLM factory, EchoLLM, and RuleReceptionistLLM tool execution."""

import pytest

from app import create_app
from app.config import Settings
from app.llm import EchoLLM, OpenAICompatibleLLM, RuleReceptionistLLM, build_llm


def test_echo_llm_repeats_last_user_message():
    llm = EchoLLM()
    reply = llm.reply(
        [
            {"role": "system", "content": "sys"},
            {"role": "user", "content": "book tomorrow"},
        ]
    )
    assert reply == "You said: book tomorrow. I'm running in echo mode."


def test_build_llm_free_providers_work_without_paid_keys():
    assert isinstance(build_llm(Settings(llm_provider="rule")), RuleReceptionistLLM)
    assert isinstance(build_llm(Settings(llm_provider="echo")), EchoLLM)
    assert isinstance(build_llm(Settings(llm_provider="ollama")), OpenAICompatibleLLM)


def test_build_llm_cloud_providers_require_keys():
    with pytest.raises(ValueError, match="OPENAI_API_KEY"):
        build_llm(Settings(llm_provider="openai", openai_api_key=""))
    with pytest.raises(ValueError, match="GROQ_API_KEY"):
        build_llm(Settings(llm_provider="groq", groq_api_key=""))
    with pytest.raises(ValueError, match="GEMINI_API_KEY"):
        build_llm(Settings(llm_provider="gemini", gemini_api_key=""))


def test_build_llm_unknown_provider_raises():
    with pytest.raises(ValueError, match="Unknown LLM_PROVIDER"):
        build_llm(Settings(llm_provider="unknown-backend"))


def test_rule_receptionist_books_and_cancels_via_multi_turn_dialogue():
    app = create_app(settings=Settings(llm_provider="rule", database_path=":memory:"))
    agent = app.state.agent

    # Turn 1: FAQ question
    t1 = agent.handle_turn("CA-RULE-1", "What are your hours and parking info?")
    assert "8:00 AM" in t1.reply_text
    assert any(e["tool_name"] == "search_knowledge_base" for e in (t1.tool_events or []))

    # Turn 2: Multi-turn booking (first service + day/slot, then name + phone)
    t2 = agent.handle_turn("CA-RULE-1", "I want to book Yoga on Tuesday at 11:00")
    assert "name" in t2.reply_text.lower()

    t3 = agent.handle_turn("CA-RULE-1", "My name is Nina Patel and phone is 555-0133")
    assert "APT-1003" in t3.reply_text
    assert any(e["tool_name"] == "book_appointment" for e in (t3.tool_events or []))

    # Turn 4: Cancel that booking
    t4 = agent.handle_turn("CA-RULE-1", "Actually please cancel APT-1003")
    assert "cancelled" in t4.reply_text.lower()


def test_rule_receptionist_greeting_does_not_trap_into_callback_loop():
    app = create_app(settings=Settings(llm_provider="rule", database_path=":memory:"))
    agent = app.state.agent

    g1 = agent.handle_turn("CA-RULE-2", "Hey")
    assert "hi there" in g1.reply_text.lower()

    g2 = agent.handle_turn("CA-RULE-2", "Hey can you listen to me?")
    assert "loud and clear" in g2.reply_text.lower()
    assert "callback" not in g2.reply_text.lower()
