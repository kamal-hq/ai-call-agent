"""Unified appointment adapter supporting standalone SQLite or the Java booking-engine REST API."""

from __future__ import annotations

import logging
from typing import Any

import httpx

from .database import AgentDatabase
from .security import validate_safe_service_url

logger = logging.getLogger(__name__)


def _slot_matches(session_slot: str, requested_slot: str) -> bool:
    if not requested_slot:
        return True
    s_low = session_slot.strip().lower()
    r_low = requested_slot.strip().lower()
    if s_low == r_low or s_low.startswith(r_low.zfill(2)):
        return True
    if s_low == "morning" and any(r_low.startswith(p) for p in ("08", "8", "09", "9", "10", "morn")):
        return True
    if s_low == "midday" and any(r_low.startswith(p) for p in ("11", "12", "13", "14", "mid", "noon")):
        return True
    if s_low == "evening" and any(r_low.startswith(p) for p in ("16", "17", "18", "19", "eve")):
        return True
    return False


def _service_matches(code: str, display_name: str, query: str) -> bool:
    if not query:
        return True
    q = query.strip().lower()
    c = code.strip().lower()
    n = display_name.strip().lower()
    if q in c or c in q or q in n or n in q:
        return True
    return any(len(tok) >= 3 and (tok in c or tok in n) for tok in q.split())


class BookingAdapter:
    """Routes receptionist appointment actions to local SQLite or booking-engine (/api/v1/*)."""

    def __init__(
        self,
        db: AgentDatabase,
        http_client: httpx.Client | None = None,
    ) -> None:
        self._db = db
        self._http_client = http_client

    def _mode_and_url(self) -> tuple[str, str]:
        profile = self._db.get_profile()
        mode = (profile.get("booking_mode") or "local").strip().lower()
        url = (profile.get("booking_engine_url") or "http://localhost:8080").strip().rstrip("/")
        return mode, url

    def _request(self, method: str, base_url: str, path: str, **kwargs: Any) -> httpx.Response:
        if self._http_client is not None:
            return self._http_client.request(method, f"{base_url}{path}", **kwargs)
        safe_base = validate_safe_service_url(base_url, allow_localhost=True)
        with httpx.Client(timeout=4.0) as client:
            return client.request(method, f"{safe_base}{path}", **kwargs)

    # ------------------------------------------------------------------
    # Availability
    # ------------------------------------------------------------------
    def check_availability(self, service: str = "", day: str = "") -> dict[str, Any]:
        mode, base_url = self._mode_and_url()
        if mode != "booking_engine":
            return self._db.check_local_availability(service=service, day=day)

        try:
            state_resp = self._request("GET", base_url, "/api/v1/state")
            state_resp.raise_for_status()
            state = state_resp.json()
            offerings_raw = state.get("config", {}).get("offerings", [])
            offering_by_code: dict[str, dict[str, Any]] = {}
            for off in offerings_raw:
                code = str(off.get("code", "")).upper()
                offering_by_code[code] = {
                    "code": code,
                    "name": off.get("name") or off.get("displayName") or code,
                    "price": off.get("price", 0),
                }

            matched_code = ""
            if service.strip():
                for code, info in offering_by_code.items():
                    if _service_matches(code, str(info["name"]), service):
                        matched_code = code
                        break
                if not matched_code:
                    names = ", ".join(str(v["name"]) for v in offering_by_code.values())
                    return {
                        "ok": False,
                        "error": f"Service '{service}' was not found in booking-engine. Available: {names}.",
                        "slots": [],
                    }

            params: dict[str, str] = {"availableOnly": "true"}
            if day.strip():
                params["day"] = day.strip()
            if matched_code:
                params["offering"] = matched_code

            sess_resp = self._request("GET", base_url, "/api/v1/sessions", params=params)
            sess_resp.raise_for_status()
            sessions = sess_resp.json()

            slots = []
            for s in sessions[:12]:
                code = str(s.get("offeringCode", "")).upper()
                off_info = offering_by_code.get(code, {"name": code, "price": 0})
                slots.append(
                    {
                        "session_id": s.get("id"),
                        "service_code": code,
                        "service_name": off_info["name"],
                        "week": s.get("week", 1),
                        "day": s.get("day"),
                        "slot": s.get("slot"),
                        "price": off_info["price"],
                        "spots_left": int(s.get("capacity", 0)) - int(s.get("booked", 0)),
                    }
                )
            return {"ok": True, "source": "booking_engine", "slots": slots, "total_open": len(sessions)}
        except Exception as exc:
            logger.warning("Booking-engine check_availability failed (%s)", type(exc).__name__)
            return {
                "ok": False,
                "error": "Could not reach booking-engine service.",
                "slots": [],
            }

    # ------------------------------------------------------------------
    # Book
    # ------------------------------------------------------------------
    def book_appointment(
        self,
        customer_name: str,
        customer_phone: str,
        service: str,
        day: str,
        slot: str,
        customer_email: str = "",
        notes: str = "",
    ) -> dict[str, Any]:
        mode, base_url = self._mode_and_url()
        if mode != "booking_engine":
            return self._db.book_local_appointment(
                customer_name=customer_name,
                customer_phone=customer_phone,
                service=service,
                day=day,
                slot=slot,
                customer_email=customer_email,
                notes=notes,
            )

        try:
            state_resp = self._request("GET", base_url, "/api/v1/state")
            state_resp.raise_for_status()
            state = state_resp.json()

            # 1. Find or create member
            member_id = ""
            clean_name = customer_name.strip().lower()
            clean_digits = "".join(ch for ch in customer_phone if ch.isdigit())
            for m in state.get("members", []):
                m_digits = "".join(ch for ch in str(m.get("phone", "")) if ch.isdigit())
                if (clean_digits and m_digits.endswith(clean_digits[-7:])) or str(m.get("name", "")).strip().lower() == clean_name:
                    member_id = str(m["id"])
                    break

            if not member_id:
                mem_resp = self._request(
                    "POST",
                    base_url,
                    "/api/v1/members",
                    json={
                        "name": customer_name.strip(),
                        "email": customer_email.strip() or "caller@phone.local",
                        "phone": customer_phone.strip(),
                    },
                )
                mem_resp.raise_for_status()
                member_id = str(mem_resp.json()["id"])

            # 2. Match target open session
            offerings_list = state.get("config", {}).get("offerings", [])
            offerings = {
                str(o.get("code", "")).upper(): (o.get("name") or o.get("displayName") or o.get("code"))
                for o in offerings_list
            }
            q_svc = service.strip().lower()
            q_day = day.strip().lower()
            q_slot = slot.strip()
            generic_svc = not q_svc or q_svc in {"meeting", "appointment", "slot", "visit", "consultation", "call", "booking"}
            default_code = str(offerings_list[0].get("code", "")).upper() if offerings_list else ""

            target_session = None
            for s in state.get("sessions", []):
                if int(s.get("booked", 0)) >= int(s.get("capacity", 1)):
                    continue
                code = str(s.get("offeringCode", "")).upper()
                off_name = str(offerings.get(code, code))
                svc_match = _service_matches(code, off_name, q_svc)
                if not svc_match and generic_svc and code == default_code:
                    svc_match = True
                day_match = str(s.get("day", "")).lower().startswith(q_day[:3]) if q_day else True
                slot_match = _slot_matches(str(s.get("slot", "")), q_slot)
                if svc_match and day_match and slot_match:
                    target_session = s
                    break

            if not target_session:
                return {
                    "ok": False,
                    "error": f"No open session found in booking-engine for {service} on {day} at {slot}.",
                }

            res_resp = self._request(
                "POST",
                base_url,
                "/api/v1/reservations",
                json={"memberId": member_id, "sessionId": target_session["id"]},
            )
            if res_resp.status_code >= 400:
                err_msg = res_resp.json().get("error", res_resp.text)
                return {"ok": False, "error": err_msg}

            snap = res_resp.json()
            created_res = next(
                (
                    r
                    for r in snap.get("reservations", [])
                    if r.get("memberId") == member_id and r.get("sessionId") == target_session["id"]
                ),
                {"id": "CONFIRMED"},
            )
            code = str(target_session.get("offeringCode", "")).upper()
            return {
                "ok": True,
                "source": "booking_engine",
                "appointment": {
                    "confirmation_code": created_res.get("id"),
                    "customer_name": customer_name.strip(),
                    "customer_phone": customer_phone.strip(),
                    "service_code": code,
                    "service_name": offerings.get(code, code),
                    "day": target_session.get("day"),
                    "slot": target_session.get("slot"),
                    "week": target_session.get("week", 1),
                    "status": "BOOKED",
                },
            }
        except Exception as exc:
            logger.warning("Booking-engine book_appointment failed (%s)", type(exc).__name__)
            return {"ok": False, "error": "Booking-engine request failed."}

    # ------------------------------------------------------------------
    # Reschedule / Cancel / Lookup / List
    # ------------------------------------------------------------------
    def reschedule_appointment(self, confirmation_code: str, new_day: str, new_slot: str) -> dict[str, Any]:
        mode, base_url = self._mode_and_url()
        if mode != "booking_engine":
            return self._db.reschedule_local_appointment(confirmation_code, new_day, new_slot)

        try:
            state_resp = self._request("GET", base_url, "/api/v1/state")
            state_resp.raise_for_status()
            state = state_resp.json()

            res_obj = next(
                (r for r in state.get("reservations", []) if str(r.get("id", "")).upper() == confirmation_code.strip().upper()),
                None,
            )
            if not res_obj:
                return {"ok": False, "error": f"Reservation {confirmation_code} not found in booking-engine."}

            old_session = next(
                (s for s in state.get("sessions", []) if s.get("id") == res_obj.get("sessionId")),
                {},
            )
            target_offering = old_session.get("offeringCode", "")
            q_day = new_day.strip().lower()
            q_slot = new_slot.strip()

            new_session = next(
                (
                    s
                    for s in state.get("sessions", [])
                    if int(s.get("booked", 0)) < int(s.get("capacity", 1))
                    and (not target_offering or s.get("offeringCode") == target_offering)
                    and str(s.get("day", "")).lower().startswith(q_day[:3])
                    and _slot_matches(str(s.get("slot", "")), q_slot)
                ),
                None,
            )
            if not new_session:
                return {"ok": False, "error": f"No open slot found on {new_day} at {new_slot}."}

            chg_resp = self._request(
                "PATCH",
                base_url,
                f"/api/v1/reservations/{res_obj['id']}/change",
                json={"sessionId": new_session["id"]},
            )
            if chg_resp.status_code >= 400:
                return {"ok": False, "error": chg_resp.json().get("error", chg_resp.text)}

            return {
                "ok": True,
                "source": "booking_engine",
                "appointment": {
                    "confirmation_code": res_obj["id"],
                    "service_code": new_session.get("offeringCode"),
                    "service_name": new_session.get("offeringCode"),
                    "day": new_session.get("day"),
                    "slot": new_session.get("slot"),
                    "status": "RESCHEDULED",
                },
            }
        except Exception as exc:
            logger.warning("Booking-engine reschedule_appointment failed (%s)", type(exc).__name__)
            return {"ok": False, "error": "Booking-engine reschedule failed."}

    def cancel_appointment(self, confirmation_code: str) -> dict[str, Any]:
        mode, base_url = self._mode_and_url()
        if mode != "booking_engine":
            return self._db.cancel_local_appointment(confirmation_code)

        try:
            resp = self._request(
                "POST",
                base_url,
                f"/api/v1/reservations/{confirmation_code.strip()}/cancel",
            )
            if resp.status_code >= 400:
                return {"ok": False, "error": resp.json().get("error", resp.text)}
            return {
                "ok": True,
                "source": "booking_engine",
                "appointment": {"confirmation_code": confirmation_code.strip(), "status": "CANCELLED"},
            }
        except Exception as exc:
            logger.warning("Booking-engine cancel_appointment failed (%s)", type(exc).__name__)
            return {"ok": False, "error": "Booking-engine cancel failed."}

    def lookup_appointments(
        self,
        customer_phone: str = "",
        customer_name: str = "",
        confirmation_code: str = "",
    ) -> dict[str, Any]:
        mode, base_url = self._mode_and_url()
        if mode != "booking_engine":
            matches = self._db.lookup_local_appointments(
                customer_phone=customer_phone,
                customer_name=customer_name,
                confirmation_code=confirmation_code,
            )
            return {"ok": True, "source": "local", "appointments": matches}

        try:
            state_resp = self._request("GET", base_url, "/api/v1/state")
            state_resp.raise_for_status()
            state = state_resp.json()
            members = {m["id"]: m for m in state.get("members", [])}
            sessions = {s["id"]: s for s in state.get("sessions", [])}

            results = []
            for r in state.get("reservations", []):
                if r.get("status") == "CANCELLED":
                    continue
                if confirmation_code.strip() and str(r.get("id", "")).upper() != confirmation_code.strip().upper():
                    continue
                mem = members.get(r.get("memberId"), {})
                if customer_name.strip() and customer_name.strip().lower() not in str(mem.get("name", "")).lower():
                    continue
                if customer_phone.strip():
                    q_dig = "".join(ch for ch in customer_phone if ch.isdigit())
                    m_dig = "".join(ch for ch in str(mem.get("phone", "")) if ch.isdigit())
                    if q_dig and not m_dig.endswith(q_dig[-7:]):
                        continue
                sess = sessions.get(r.get("sessionId"), {})
                results.append(
                    {
                        "confirmation_code": r.get("id"),
                        "customer_name": mem.get("name", ""),
                        "customer_phone": mem.get("phone", ""),
                        "service_code": sess.get("offeringCode", ""),
                        "service_name": sess.get("offeringCode", ""),
                        "day": sess.get("day", ""),
                        "slot": sess.get("slot", ""),
                        "status": r.get("status", "BOOKED"),
                    }
                )
            return {"ok": True, "source": "booking_engine", "appointments": results}
        except Exception as exc:
            logger.warning("Booking-engine lookup_appointments failed (%s)", type(exc).__name__)
            return {"ok": False, "error": "Booking-engine lookup failed.", "appointments": []}

    def list_appointments(self, status: str = "") -> list[dict[str, Any]]:
        mode, _ = self._mode_and_url()
        if mode != "booking_engine":
            return self._db.list_local_appointments(status=status)
        res = self.lookup_appointments()
        items = res.get("appointments", [])
        if status.strip():
            items = [i for i in items if str(i.get("status", "")).upper() == status.strip().upper()]
        return items
