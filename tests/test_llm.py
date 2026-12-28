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


def test_openai_compatible_llm_preserves_thought_signature_and_recovers_on_round2():
    from types import SimpleNamespace

    captured_calls: list[list[dict]] = []

    class FakeMessage:
        def __init__(self, content, tool_calls=None, dumped=None):
            self.content = content
            self.tool_calls = tool_calls
            self._dumped = dumped

        def model_dump(self, exclude_none=True):
            return self._dumped

    class FakeCompletions:
        def __init__(self, fail_second=False):
            self.step = 0
            self.fail_second = fail_second

        def create(self, **kwargs):
            captured_calls.append(list(kwargs["messages"]))
            self.step += 1
            if self.step == 1:
                tc = SimpleNamespace(
                    id="call_1",
                    function=SimpleNamespace(name="check_availability", arguments='{"day":"Monday"}'),
                )
                dumped = {
                    "role": "assistant",
                    "tool_calls": [
                        {
                            "id": "call_1",
                            "type": "function",
                            "function": {"name": "check_availability", "arguments": '{"day":"Monday"}'},
                            "extra_content": {"google": {"thought_signature": "sig-abc-123"}},
                        }
                    ],
                }
                msg = FakeMessage(None, tool_calls=[tc], dumped=dumped)
                return SimpleNamespace(choices=[SimpleNamespace(message=msg)], usage=SimpleNamespace(total_tokens=20))
            if self.fail_second:
                raise RuntimeError("transient upstream error")
            msg = FakeMessage("Monday is open at 09:00 and 11:00.")
            return SimpleNamespace(choices=[SimpleNamespace(message=msg)], usage=SimpleNamespace(total_tokens=15))

    app = create_app(settings=Settings(llm_provider="rule", database_path=":memory:"))
    llm = OpenAICompatibleLLM(api_key="dummy", model="gemini-2.5-flash", provider_label="gemini")
    llm._client = SimpleNamespace(chat=SimpleNamespace(completions=FakeCompletions(fail_second=False)))
    from app.tools import CallSessionContext

    ctx = CallSessionContext(call_sid="CA-SIG-1")
    reply = llm.reply_with_tools([{"role": "user", "content": "Open slots Monday?"}], app.state.tool_executor, ctx)
    assert "09:00" in reply
    # Second request preserved extra_content.google.thought_signature
    round2_msgs = captured_calls[1]
    assert round2_msgs[1]["tool_calls"][0]["extra_content"]["google"]["thought_signature"] == "sig-abc-123"

    # When round 2 fails after tool succeeded, return tool spoken_hint instead of generic error
    llm_fail = OpenAICompatibleLLM(api_key="dummy", model="gemini-2.5-flash", provider_label="gemini")
    llm_fail._client = SimpleNamespace(chat=SimpleNamespace(completions=FakeCompletions(fail_second=True)))
    ctx2 = CallSessionContext(call_sid="CA-SIG-2")
    recovered = llm_fail.reply_with_tools([{"role": "user", "content": "Open slots Monday?"}], app.state.tool_executor, ctx2)
    assert "open options include" in recovered.lower()
    assert "trouble connecting" not in recovered.lower()


def test_generic_meeting_this_monday_10am_with_caller_id_books_successfully():
    app = create_app(settings=Settings(llm_provider="rule", database_path=":memory:"))
    app.state.db.apply_business_template("medical")
    res = app.state.booking.book_appointment(
        customer_name="Kamal",
        customer_phone="+923001234567",
        service="meeting",
        day="this Monday",
        slot="10:00 AM",
    )
    assert res["ok"] is True
    assert res["appointment"]["day"] == "Monday"
    assert res["appointment"]["slot"] == "10:00"
    assert res["appointment"]["service_name"] == "General Health Checkup"


def test_settings_auto_provider_resolution(monkeypatch):
    monkeypatch.setenv("LLM_PROVIDER", "auto")
    monkeypatch.setenv("GROQ_API_KEY", "")
    monkeypatch.setenv("GEMINI_API_KEY", "test-gem-key")
    monkeypatch.setenv("OPENAI_API_KEY", "")
    monkeypatch.setattr("app.config.load_dotenv", lambda: None)
    assert Settings.from_env().llm_provider == "gemini"

    monkeypatch.setenv("GROQ_API_KEY", "test-groq-key")
    assert Settings.from_env().llm_provider == "groq"
