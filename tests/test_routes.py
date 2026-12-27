"""Tests for FastAPI TwiML webhooks, Media Stream TwiML upgrade, transfer, and signature verification."""

from fastapi.testclient import TestClient
from twilio.request_validator import RequestValidator

from app import create_app
from app.config import Settings


def _make_client(
    validate_sig: bool = False,
    llm_provider: str = "echo",
    voice_mode: str = "gather",
    transfer_number: str = "",
):
    settings = Settings(
        llm_provider=llm_provider,
        validate_twilio_signature=validate_sig,
        twilio_auth_token="test-token" if validate_sig else "",
        voice_mode=voice_mode,
        transfer_number=transfer_number,
        database_path=":memory:",
    )
    app = create_app(settings=settings)
    return app, TestClient(app)


def test_incoming_returns_gather_and_say_with_barge_in():
    _, client = _make_client()
    resp = client.post("/voice/incoming", data={"CallSid": "CA100"})
    body = resp.text
    assert resp.status_code == 200
    assert "text/xml" in resp.headers["content-type"]
    assert "<Gather" in body
    assert 'bargeIn="true"' in body
    assert "<Say" in body


def test_incoming_stream_mode_returns_connect_stream_twiml():
    _, client = _make_client(voice_mode="stream")
    resp = client.post("/voice/incoming", data={"CallSid": "CA100S", "From": "+15550101"})
    body = resp.text
    assert resp.status_code == 200
    assert "<Connect>" in body
    assert "<Stream" in body
    assert "/ws/twilio-media" in body


def test_legacy_voice_route_works():
    _, client = _make_client()
    resp = client.post("/voice", data={"CallSid": "CA101"})
    assert resp.status_code == 200
    assert "<Gather" in body if (body := resp.text) else False


def test_respond_echoes_and_continues_gather():
    _, client = _make_client(llm_provider="echo")
    resp = client.post(
        "/voice/respond",
        data={"CallSid": "CA102", "SpeechResult": "hello"},
    )
    body = resp.text
    assert resp.status_code == 200
    assert "You said: hello" in body
    assert "<Gather" in body


def test_respond_goodbye_hangs_up_and_persists_call():
    app, client = _make_client(llm_provider="echo")
    client.post("/voice/respond", data={"CallSid": "CA103", "SpeechResult": "hi"})
    resp = client.post("/voice/respond", data={"CallSid": "CA103", "SpeechResult": "goodbye"})
    body = resp.text
    assert resp.status_code == 200
    assert "<Hangup" in body
    assert len(app.state.store.history("CA103")) == 1
    saved_call = app.state.db.get_call("CA103")
    assert saved_call is not None
    assert saved_call["status"] == "completed"


def test_respond_transfer_emits_dial_twiml():
    _, client = _make_client(llm_provider="rule", transfer_number="+15559990000")
    resp = client.post(
        "/voice/respond",
        data={"CallSid": "CA103T", "SpeechResult": "Please transfer me to a human representative"},
    )
    body = resp.text
    assert resp.status_code == 200
    assert "<Dial>+15559990000</Dial>" in body


def test_empty_respond_reprompts():
    _, client = _make_client()
    resp = client.post("/voice/respond", data={"CallSid": "CA104", "SpeechResult": ""})
    body = resp.text
    assert resp.status_code == 200
    assert "<Gather" in body
    assert "repeat it" in body.lower()


def test_status_completed_clears_active_history():
    app, client = _make_client()
    client.post("/voice/respond", data={"CallSid": "CA105", "SpeechResult": "testing"})
    assert len(app.state.store.history("CA105")) == 3

    resp = client.post(
        "/voice/status",
        data={"CallSid": "CA105", "CallStatus": "completed"},
    )
    assert resp.status_code == 204
    assert len(app.state.store.history("CA105")) == 1


def test_health_returns_200():
    _, client = _make_client(llm_provider="echo")
    resp = client.get("/health")
    assert resp.status_code == 200
    data = resp.json()
    assert data["status"] == "ok"
    assert data["llm_provider"] == "echo"


def test_signature_validation_rejects_missing_and_accepts_valid_header():
    _, client = _make_client(validate_sig=True)
    resp = client.post("/voice/incoming", data={"CallSid": "CA106"})
    assert resp.status_code == 403

    params = {"CallSid": "CA106"}
    sig = RequestValidator("test-token").compute_signature("http://testserver/voice/incoming", params)
    ok_resp = client.post(
        "/voice/incoming",
        data=params,
        headers={"X-Twilio-Signature": sig},
    )
    assert ok_resp.status_code == 200
