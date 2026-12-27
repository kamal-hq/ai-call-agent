"""Tests for REST Control API (/api/v1/*), WebSockets, Simulator, and booking-engine Java adapter."""

import json
from unittest.mock import AsyncMock, patch

from fastapi.testclient import TestClient
import httpx

from app import create_app
from app.config import Settings
from app.tts import TTSUnavailableError


def test_simulator_page_and_control_api_crud():
    app = create_app(settings=Settings(llm_provider="rule", database_path=":memory:"))
    client = TestClient(app)

    root_resp = client.get("/")
    assert root_resp.status_code == 200
    assert "VoxDesk" in root_resp.text

    fav_resp = client.get("/favicon.svg")
    assert fav_resp.status_code == 200
    assert "<svg" in fav_resp.text
    assert "linearGradient" not in fav_resp.text
    assert "radialGradient" not in fav_resp.text
    assert "media-src 'self' blob: data:" in fav_resp.headers.get("Content-Security-Policy", "")

    old_fav = client.get("/favicon.png")
    assert "image/png" not in old_fav.headers.get("content-type", "")

    sim_resp = client.get("/simulator")
    assert sim_resp.status_code == 200
    assert "Live Browser Phone Simulator" in sim_resp.text

    providers = client.get("/api/v1/providers").json()
    assert providers["active_llm_provider"] == "rule"
    assert len(providers["llm_providers"]) >= 5

    # Hot-swap provider validation & live switch
    bad_swap = client.post("/api/v1/providers/activate", json={"provider": "groq"})
    assert bad_swap.status_code == 400
    ok_swap = client.post("/api/v1/providers/activate", json={"provider": "echo"})
    assert ok_swap.status_code == 200
    assert ok_swap.json()["active_llm_provider"] == "echo"
    client.post("/api/v1/providers/activate", json={"provider": "rule"})

    # Profile update
    prof = client.put("/api/v1/profile", json={"business_name": "Summit Clinic", "agent_name": "Maya"}).json()
    assert prof["business_name"] == "Summit Clinic"
    assert prof["agent_name"] == "Maya"

    # Knowledge Base CRUD
    created_kb = client.post(
        "/api/v1/knowledge",
        json={"title": "Insurance Policy", "content": "We accept major PPO plans.", "category": "billing"},
    )
    assert created_kb.status_code == 201
    kb_id = created_kb.json()["id"]

    search_kb = client.get("/api/v1/knowledge?q=PPO").json()
    assert any(item["id"] == kb_id for item in search_kb)

    del_kb = client.delete(f"/api/v1/knowledge/{kb_id}")
    assert del_kb.status_code == 200

    # Appointments REST CRUD
    avail = client.get("/api/v1/appointments/availability?service=Yoga&day=Thursday").json()
    assert avail["ok"] is True
    assert len(avail["slots"]) > 0

    booked = client.post(
        "/api/v1/appointments",
        json={
            "customer_name": "Liam Chen",
            "customer_phone": "+15550171",
            "service": "Pilates",
            "day": "Thursday",
            "slot": "14:00",
        },
    )
    assert booked.status_code == 201
    code = booked.json()["appointment"]["confirmation_code"]

    resched = client.patch(
        f"/api/v1/appointments/{code}/reschedule",
        json={"new_day": "Friday", "new_slot": "16:30"},
    )
    assert resched.status_code == 200
    assert resched.json()["appointment"]["day"] == "Friday"

    cancelled = client.post(f"/api/v1/appointments/{code}/cancel")
    assert cancelled.status_code == 200
    assert cancelled.json()["appointment"]["status"] == "CANCELLED"

    # Simulated outbound dial
    out = client.post("/api/v1/calls/outbound", json={"to_number": "+15550199", "simulate": True})
    assert out.status_code == 200
    assert out.json()["call_sid"].startswith("CA-SIM-OUT-")


def test_browser_call_websocket_books_appointment_and_logs_transcript():
    app = create_app(settings=Settings(llm_provider="rule", database_path=":memory:"))
    client = TestClient(app)

    with client.websocket_connect("/ws/browser-call?caller_number=%2B15550155") as ws:
        started = ws.receive_json()
        assert started["type"] == "call_started"
        call_sid = started["call_sid"]

        ws.send_json(
            {
                "type": "user_speech",
                "text": "Book HIIT on Friday at 09:00 for Jordan Lee, 555-0155",
            }
        )
        reply = ws.receive_json()
        assert reply["type"] == "assistant_reply"
        assert "APT-1003" in reply["text"]
        assert any(te["tool_name"] == "book_appointment" for te in reply["tool_events"])

        ws.send_json({"type": "hangup"})
        ended = ws.receive_json()
        assert ended["type"] == "call_ended"

    call_detail = client.get(f"/api/v1/calls/{call_sid}").json()
    assert call_detail["status"] == "completed"
    assert call_detail["outcome"] == "booked_appointment"
    assert len(call_detail["messages"]) >= 3


def test_twilio_media_stream_mock_websocket_lifecycle():
    app = create_app(settings=Settings(llm_provider="rule", realtime_provider="mock", database_path=":memory:"))
    client = TestClient(app)

    with client.websocket_connect("/ws/twilio-media") as ws:
        ws.send_text(json.dumps({"event": "connected", "protocol": "Call"}))
        assert ws.receive_json()["event"] == "ack"

        ws.send_text(
            json.dumps(
                {
                    "event": "start",
                    "start": {"streamSid": "MZ100", "callSid": "CA-STREAM-1", "customParameters": {"caller": "+15550111"}},
                }
            )
        )
        greet_pkt = ws.receive_json()
        assert greet_pkt["event"] == "mark"
        assert "Harbor Wellness" in greet_pkt["transcript"]

        ws.send_text(json.dumps({"event": "barge_in"}))
        assert ws.receive_json() == {"event": "clear", "streamSid": "MZ100"}

        ws.send_text(json.dumps({"event": "simulated_speech", "text": "What are your prices?"}))
        turn_pkt = ws.receive_json()
        assert "25 dollars" in turn_pkt["transcript"]

        ws.send_text(json.dumps({"event": "stop"}))
        stop_pkt = ws.receive_json()
        assert stop_pkt["event"] == "stopped"


def test_booking_engine_java_api_adapter_integration():
    """Verify BookingAdapter speaks the exact /api/v1/* contract of booking-engine."""
    mock_state = {
        "config": {
            "offerings": [
                {"code": "YOGA", "name": "Yoga Flow", "price": 25.0},
            ]
        },
        "members": [],
        "sessions": [
            {"id": "S001", "offeringCode": "YOGA", "week": 1, "day": "Monday", "slot": "09:00", "booked": 1, "capacity": 4},
            {"id": "S002", "offeringCode": "YOGA", "week": 1, "day": "Tuesday", "slot": "11:00", "booked": 0, "capacity": 4},
        ],
        "reservations": [],
    }

    def handler(request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if request.method == "GET" and path == "/api/v1/state":
            return httpx.Response(200, json=mock_state)
        if request.method == "GET" and path == "/api/v1/sessions":
            return httpx.Response(200, json=mock_state["sessions"])
        if request.method == "POST" and path == "/api/v1/members":
            body = json.loads(request.content.decode())
            created = {"id": "M01", "name": body["name"], "email": body["email"], "phone": body["phone"]}
            mock_state["members"].append(created)
            return httpx.Response(201, json=created)
        if request.method == "POST" and path == "/api/v1/reservations":
            body = json.loads(request.content.decode())
            res = {"id": "R001", "memberId": body["memberId"], "sessionId": body["sessionId"], "status": "BOOKED"}
            mock_state["reservations"].insert(0, res)
            return httpx.Response(201, json=mock_state)
        if request.method == "PATCH" and path == "/api/v1/reservations/R001/change":
            body = json.loads(request.content.decode())
            mock_state["reservations"][0]["sessionId"] = body["sessionId"]
            return httpx.Response(200, json=mock_state)
        if request.method == "POST" and path == "/api/v1/reservations/R001/cancel":
            mock_state["reservations"][0]["status"] = "CANCELLED"
            return httpx.Response(200, json=mock_state)
        return httpx.Response(404, json={"error": "not found"})

    mock_http = httpx.Client(transport=httpx.MockTransport(handler))
    settings = Settings(
        llm_provider="rule",
        booking_mode="booking_engine",
        booking_engine_url="http://booking.local",
        database_path=":memory:",
    )
    app = create_app(settings=settings, booking_http_client=mock_http)
    agent = app.state.agent

    turn_book = agent.handle_turn("CA-BE-1", "Book Yoga on Monday at 09:00 for Omar Farooq, 555-0166")
    assert "R001" in turn_book.reply_text

    turn_resched = agent.handle_turn("CA-BE-1", "Reschedule R001 to Tuesday at 11:00")
    assert "Tuesday" in turn_resched.reply_text

    turn_cancel = agent.handle_turn("CA-BE-1", "Cancel R001")
    assert "cancelled" in turn_cancel.reply_text.lower()


def test_services_crud_and_templates_drive_dynamic_rule_brain():
    app = create_app(settings=Settings(llm_provider="rule", database_path=":memory:"))
    client = TestClient(app)

    # Services list & upsert
    svc_res = client.get("/api/v1/services")
    assert svc_res.status_code == 200
    assert len(svc_res.json()["services"]) == 4

    created = client.post(
        "/api/v1/services",
        json={"code": "MASSAGE", "name": "Deep Tissue Massage", "price": 85, "duration_min": 60, "capacity": 2},
    )
    assert created.status_code == 201
    assert created.json()["service"]["code"] == "MASSAGE"

    # Delete custom service
    deleted = client.delete("/api/v1/services/MASSAGE")
    assert deleted.status_code == 200

    # Cannot delete the last remaining service
    for code in ("YOGA", "PILATES", "HIIT"):
        client.delete(f"/api/v1/services/{code}")
    last_del = client.delete("/api/v1/services/CONSULT")
    assert last_del.status_code == 400

    # Schedule slots validation
    bad_slots = client.put("/api/v1/profile", json={"schedule_slots": "bad-time"})
    assert bad_slots.status_code == 400
    ok_slots = client.put("/api/v1/profile", json={"schedule_slots": "09:00,10:30,14:00"})
    assert ok_slots.status_code == 200
    assert ok_slots.json()["schedule_slots"] == "09:00,10:30,14:00"

    # Apply dental template & verify dynamic offline brain books Routine Cleaning & Exam at 10:30
    tpl = client.post("/api/v1/templates/dental")
    assert tpl.status_code == 200
    assert tpl.json()["profile"]["business_name"] == "Summit Dental Care"

    turn = app.state.agent.handle_turn(
        "CA-DENTAL-1",
        "Book a cleaning on Tuesday at 10:30 for Zara Khan, 555-0192",
    )
    assert "Routine Cleaning & Exam" in turn.reply_text
    assert "10:30" in turn.reply_text
    assert "APT-" in turn.reply_text


def test_tts_endpoint_validation_audio_and_unavailable_fallback():
    app = create_app(settings=Settings(llm_provider="rule", database_path=":memory:"))
    client = TestClient(app)

    assert client.post("/api/v1/tts", json={"text": "   "}).status_code == 400
    assert client.post("/api/v1/tts", json={"text": "a" * 750}).status_code == 400

    with patch("app.routes_api.synthesize_speech_mp3", new=AsyncMock(return_value=b"ID3" + b"\x00" * 32)):
        ok = client.post("/api/v1/tts", json={"text": "Hello from VoxDesk"})
        assert ok.status_code == 200
        assert ok.headers["content-type"].startswith("audio/mpeg")
        assert ok.content.startswith(b"ID3")

    with patch("app.routes_api.synthesize_speech_mp3", new=AsyncMock(side_effect=TTSUnavailableError("down"))):
        down = client.post("/api/v1/tts", json={"text": "Hello"})
        assert down.status_code == 503
