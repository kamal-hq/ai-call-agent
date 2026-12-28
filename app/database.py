"""SQLite persistence for receptionist profile, knowledge base, call transcripts, bookings, and callbacks."""

from __future__ import annotations

import json
import re
import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from .config import Settings

DEFAULT_DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday")
DEFAULT_SLOTS = ("09:00", "11:00", "14:00", "16:30")

SEED_SERVICES = (
    ("YOGA", "Yoga Flow", 25.0, 50, 4),
    ("PILATES", "Reformer Pilates", 30.0, 50, 4),
    ("HIIT", "HIIT Conditioning", 28.0, 45, 4),
    ("CONSULT", "Wellness Consultation", 60.0, 45, 2),
)

SEED_KNOWLEDGE = (
    (
        "hours_location",
        "Business Hours & Location",
        "hours open close location address parking where when",
        "We are open Monday through Saturday from 8:00 AM to 7:00 PM at 240 Harbor Avenue, Suite 3B. Free visitor parking is available right behind the building.",
    ),
    (
        "pricing",
        "Services & Pricing",
        "price cost services classes fee yoga pilates hiit consultation how much",
        "We offer Yoga Flow for 25 dollars, Reformer Pilates for 30 dollars, HIIT Conditioning for 28 dollars, and private Wellness Consultations for 60 dollars.",
    ),
    (
        "policy",
        "Cancellation & Rescheduling Policy",
        "cancel reschedule policy refund late change appointment",
        "You can reschedule or cancel free of charge up to 4 hours before your appointment. Just share your confirmation code, name, or phone number.",
    ),
    (
        "first_visit",
        "First-Time Visitor Preparation",
        "bring mat towel first visit prepare arrive early water",
        "Please arrive 10 minutes early for your first visit. Complimentary mats, towels, and filtered water are provided.",
    ),
    (
        "memberships",
        "Memberships & Class Packs",
        "membership monthly unlimited package pack discount pass",
        "Our unlimited monthly membership is 149 dollars per month, and our 5-session flex pack is 120 dollars with no expiration date.",
    ),
)

BUSINESS_TEMPLATES: dict[str, dict[str, Any]] = {
    "wellness": {
        "id": "wellness",
        "label": "Harbor Wellness Studio",
        "agent_name": "Ava",
        "business_name": "Harbor Wellness Studio",
        "business_hours": "Monday to Saturday, 8:00 AM to 7:00 PM",
        "voice": "Polly.Joanna",
        "schedule_slots": "09:00,11:00,14:00,16:30",
        "services": SEED_SERVICES,
        "knowledge": SEED_KNOWLEDGE,
    },
    "dental": {
        "id": "dental",
        "label": "Summit Dental Care",
        "agent_name": "Maya",
        "business_name": "Summit Dental Care",
        "business_hours": "Monday to Saturday, 8:30 AM to 6:00 PM",
        "voice": "Polly.Joanna",
        "schedule_slots": "09:00,10:30,13:30,15:30",
        "services": (
            ("CLEAN", "Routine Cleaning & Exam", 95.0, 45, 2),
            ("WHITE", "Laser Teeth Whitening", 220.0, 60, 1),
            ("EMERG", "Same-Day Toothache Exam", 110.0, 30, 2),
            ("ORTHO", "Invisalign Consultation", 75.0, 40, 2),
        ),
        "knowledge": (
            (
                "hours_location",
                "Clinic Hours & Parking",
                "hours open close location address parking where when",
                "Summit Dental Care is open Monday through Saturday from 8:30 AM to 6:00 PM at 180 Ridgeway Medical Plaza, Suite 210, with free patient parking out front.",
            ),
            (
                "insurance",
                "Insurance & Payment Plans",
                "insurance dental ppo delta cigna payment plan finance",
                "We accept most major PPO dental plans including Delta Dental, Cigna, and Aetna, and offer 0 percent monthly payment plans for whitening and Invisalign.",
            ),
            (
                "emergency",
                "Emergency & Toothache Visits",
                "emergency pain toothache broken chipped urgent same day",
                "We reserve same-day toothache exam slots every afternoon for sudden pain, swelling, or chipped teeth. Call us early or ask me to check 13:30 or 15:30 openings.",
            ),
            (
                "policy",
                "Cancellation & Rescheduling Policy",
                "cancel reschedule policy fee late change appointment",
                "You can reschedule or cancel free of charge with at least 24 hours notice using your confirmation code, name, or phone number.",
            ),
        ),
    },
    "medical": {
        "id": "medical",
        "label": "Northstar Family Clinic",
        "agent_name": "Clara",
        "business_name": "Northstar Family Clinic",
        "business_hours": "Monday to Saturday, 8:00 AM to 6:30 PM",
        "voice": "Polly.Amy",
        "schedule_slots": "08:30,10:00,14:00,16:00",
        "services": (
            ("CHECKUP", "General Health Checkup", 110.0, 30, 3),
            ("PEDIA", "Pediatric Wellness Visit", 95.0, 30, 2),
            ("LABS", "Blood Panel & Diagnostics", 65.0, 20, 4),
            ("TELE", "Telehealth Follow-Up", 70.0, 20, 4),
        ),
        "knowledge": (
            (
                "hours_location",
                "Clinic Hours & Directions",
                "hours open close location address parking where when",
                "Northstar Family Clinic is open Monday through Saturday from 8:00 AM to 6:30 PM at 420 Oakridge Boulevard. Covered parking is available beside the main entrance.",
            ),
            (
                "pricing",
                "Visit Fees & Insurance",
                "price cost fee checkup pediatric labs telehealth insurance",
                "Self-pay visits are 110 dollars for a General Health Checkup, 95 dollars for Pediatric Wellness, 65 dollars for Blood Panel & Diagnostics, and 70 dollars for Telehealth Follow-Ups. Major insurance plans are accepted.",
            ),
            (
                "preparation",
                "What to Bring to Your Visit",
                "bring id insurance fasting blood test lab prepare",
                "Please bring a photo ID, insurance card, and list of current medications. For fasting blood panels, drink only water for 8 hours before your morning appointment.",
            ),
            (
                "policy",
                "Cancellation & Prescription Refills",
                "cancel reschedule refill prescription policy change",
                "Appointments may be rescheduled free of charge up to 4 hours before your slot. For urgent prescription refills, leave a callback message for our nursing desk.",
            ),
        ),
    },
    "agency": {
        "id": "agency",
        "label": "Apex Digital Advisory",
        "agent_name": "Liam",
        "business_name": "Apex Digital Advisory",
        "business_hours": "Monday to Friday, 9:00 AM to 6:00 PM",
        "voice": "Polly.Matthew",
        "schedule_slots": "10:00,11:30,14:00,16:00",
        "services": (
            ("DISC", "Discovery Strategy Call", 0.0, 30, 3),
            ("ARCH", "Architecture & AI Audit", 250.0, 60, 1),
            ("CRM", "Custom CRM Scoping", 150.0, 45, 2),
            ("ONBOARD", "Client Kickoff Session", 0.0, 45, 2),
        ),
        "knowledge": (
            (
                "hours_location",
                "Office Hours & Meeting Format",
                "hours open close location zoom remote office where when",
                "Apex Digital Advisory operates Monday through Friday from 9:00 AM to 6:00 PM. All discovery calls and audits are hosted live over Google Meet or Zoom.",
            ),
            (
                "pricing",
                "Advisory Services & Rates",
                "price cost rate discovery audit crm scoping fee how much",
                "Discovery Strategy Calls and Client Kickoff Sessions are complimentary. Custom CRM Scoping is 150 dollars, and an Architecture & AI Audit is 250 dollars, credited toward any build engagement.",
            ),
            (
                "turnaround",
                "Project Timelines & Delivery",
                "timeline how long delivery build website crm process",
                "Most web and CRM builds deliver an interactive milestone within 2 to 4 weeks, starting with a Discovery Strategy Call to map scope, integrations, and budget.",
            ),
            (
                "policy",
                "Rescheduling & NDAs",
                "cancel reschedule nda confidentiality policy change",
                "You can move or cancel any strategy call with 2 hours notice. Mutual NDAs are gladly signed before reviewing private codebases or internal data.",
            ),
        ),
    },
}


def _utc_now() -> str:
    return datetime.now(timezone.utc).replace(microsecond=0).isoformat()


class AgentDatabase:
    """Thread-safe SQLite repository for the AI Call Agent."""

    def __init__(self, db_path: str = "data/call_agent.db", settings: Settings | None = None) -> None:
        self._db_path = db_path
        self._lock = threading.RLock()
        self._persistent_conn: sqlite3.Connection | None = None

        if db_path == ":memory:":
            self._persistent_conn = sqlite3.connect(":memory:", check_same_thread=False)
            self._persistent_conn.row_factory = sqlite3.Row
        else:
            target = Path(db_path)
            target.parent.mkdir(parents=True, exist_ok=True)

        self._init_schema(settings or Settings())

    def _connect(self) -> sqlite3.Connection:
        if self._persistent_conn is not None:
            return self._persistent_conn
        conn = sqlite3.connect(self._db_path, check_same_thread=False)
        conn.row_factory = sqlite3.Row
        conn.execute("PRAGMA journal_mode=WAL;")
        return conn

    def _close_if_transient(self, conn: sqlite3.Connection) -> None:
        if self._persistent_conn is None:
            conn.close()

    def _init_schema(self, settings: Settings) -> None:
        with self._lock:
            conn = self._connect()
            try:
                conn.executescript(
                    """
                    CREATE TABLE IF NOT EXISTS agent_profile (
                        id INTEGER PRIMARY KEY CHECK (id = 1),
                        agent_name TEXT NOT NULL,
                        business_name TEXT NOT NULL,
                        business_hours TEXT NOT NULL,
                        greeting TEXT NOT NULL,
                        system_prompt TEXT NOT NULL,
                        voice TEXT NOT NULL,
                        language TEXT NOT NULL,
                        voice_mode TEXT NOT NULL,
                        transfer_number TEXT NOT NULL,
                        booking_mode TEXT NOT NULL,
                        booking_engine_url TEXT NOT NULL,
                        active_llm_provider TEXT NOT NULL DEFAULT '',
                        schedule_slots TEXT NOT NULL DEFAULT '09:00,11:00,14:00,16:30',
                        updated_at TEXT NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS knowledge_items (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        category TEXT NOT NULL,
                        title TEXT NOT NULL,
                        keywords TEXT NOT NULL,
                        content TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS local_services (
                        code TEXT PRIMARY KEY,
                        name TEXT NOT NULL,
                        price REAL NOT NULL,
                        duration_min INTEGER NOT NULL,
                        capacity INTEGER NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS local_appointments (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        confirmation_code TEXT NOT NULL UNIQUE,
                        customer_name TEXT NOT NULL,
                        customer_phone TEXT NOT NULL,
                        customer_email TEXT NOT NULL DEFAULT '',
                        service_code TEXT NOT NULL,
                        service_name TEXT NOT NULL,
                        day TEXT NOT NULL,
                        slot TEXT NOT NULL,
                        notes TEXT NOT NULL DEFAULT '',
                        status TEXT NOT NULL DEFAULT 'BOOKED',
                        created_at TEXT NOT NULL,
                        updated_at TEXT NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS calls (
                        call_sid TEXT PRIMARY KEY,
                        channel TEXT NOT NULL,
                        direction TEXT NOT NULL DEFAULT 'inbound',
                        caller_number TEXT NOT NULL DEFAULT '',
                        to_number TEXT NOT NULL DEFAULT '',
                        status TEXT NOT NULL DEFAULT 'in-progress',
                        outcome TEXT NOT NULL DEFAULT 'general_inquiry',
                        summary TEXT NOT NULL DEFAULT '',
                        started_at TEXT NOT NULL,
                        ended_at TEXT NOT NULL DEFAULT '',
                        duration_sec INTEGER NOT NULL DEFAULT 0
                    );

                    CREATE TABLE IF NOT EXISTS call_messages (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        call_sid TEXT NOT NULL,
                        role TEXT NOT NULL,
                        content TEXT NOT NULL,
                        tool_name TEXT NOT NULL DEFAULT '',
                        tool_args_json TEXT NOT NULL DEFAULT '',
                        created_at TEXT NOT NULL
                    );

                    CREATE TABLE IF NOT EXISTS callback_requests (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        call_sid TEXT NOT NULL DEFAULT '',
                        caller_name TEXT NOT NULL,
                        caller_phone TEXT NOT NULL,
                        reason TEXT NOT NULL,
                        urgency TEXT NOT NULL DEFAULT 'normal',
                        status TEXT NOT NULL DEFAULT 'PENDING',
                        created_at TEXT NOT NULL
                    );
                    """
                )

                now = _utc_now()
                cols = {
                    r["name"] for r in conn.execute("PRAGMA table_info(agent_profile)").fetchall()
                }
                if "active_llm_provider" not in cols:
                    conn.execute(
                        "ALTER TABLE agent_profile ADD COLUMN active_llm_provider TEXT NOT NULL DEFAULT ''"
                    )
                if "schedule_slots" not in cols:
                    conn.execute(
                        "ALTER TABLE agent_profile ADD COLUMN schedule_slots TEXT NOT NULL DEFAULT '09:00,11:00,14:00,16:30'"
                    )
                row = conn.execute("SELECT id FROM agent_profile WHERE id = 1").fetchone()
                if row is None:
                    conn.execute(
                        """
                        INSERT INTO agent_profile (
                            id, agent_name, business_name, business_hours, greeting,
                            system_prompt, voice, language, voice_mode, transfer_number,
                            booking_mode, booking_engine_url, active_llm_provider, schedule_slots, updated_at
                        ) VALUES (1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                        """,
                        (
                            settings.agent_name,
                            settings.business_name,
                            settings.business_hours,
                            settings.resolved_greeting(),
                            settings.agent_system_prompt,
                            settings.voice,
                            settings.language,
                            settings.voice_mode,
                            settings.transfer_number,
                            settings.booking_mode,
                            settings.booking_engine_url,
                            settings.llm_provider,
                            ",".join(DEFAULT_SLOTS),
                            now,
                        ),
                    )

                kb_count = conn.execute("SELECT COUNT(*) FROM knowledge_items").fetchone()[0]
                if kb_count == 0:
                    for category, title, keywords, content in SEED_KNOWLEDGE:
                        conn.execute(
                            """
                            INSERT INTO knowledge_items (category, title, keywords, content, updated_at)
                            VALUES (?, ?, ?, ?, ?)
                            """,
                            (category, title, keywords, content, now),
                        )

                svc_count = conn.execute("SELECT COUNT(*) FROM local_services").fetchone()[0]
                if svc_count == 0:
                    for code, name, price, duration_min, capacity in SEED_SERVICES:
                        conn.execute(
                            """
                            INSERT INTO local_services (code, name, price, duration_min, capacity)
                            VALUES (?, ?, ?, ?, ?)
                            """,
                            (code, name, price, duration_min, capacity),
                        )

                apt_count = conn.execute("SELECT COUNT(*) FROM local_appointments").fetchone()[0]
                if apt_count == 0:
                    conn.execute(
                        """
                        INSERT INTO local_appointments (
                            confirmation_code, customer_name, customer_phone, customer_email,
                            service_code, service_name, day, slot, notes, status, created_at, updated_at
                        ) VALUES
                        ('APT-1001', 'Elena Rostova', '+15550142', 'elena@example.com', 'YOGA', 'Yoga Flow', 'Monday', '09:00', 'First visit', 'BOOKED', ?, ?),
                        ('APT-1002', 'Marcus Vance', '+15550188', 'marcus@example.com', 'PILATES', 'Reformer Pilates', 'Wednesday', '14:00', '', 'BOOKED', ?, ?)
                        """,
                        (now, now, now, now),
                    )

                conn.commit()
            finally:
                self._close_if_transient(conn)

    # ------------------------------------------------------------------
    # Receptionist Profile
    # ------------------------------------------------------------------
    def get_profile(self) -> dict[str, Any]:
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute("SELECT * FROM agent_profile WHERE id = 1").fetchone()
                return dict(row) if row else {}
            finally:
                self._close_if_transient(conn)

    def update_profile(self, patch: dict[str, Any]) -> dict[str, Any]:
        allowed = {
            "agent_name",
            "business_name",
            "business_hours",
            "greeting",
            "system_prompt",
            "voice",
            "language",
            "voice_mode",
            "transfer_number",
            "booking_mode",
            "booking_engine_url",
            "active_llm_provider",
            "schedule_slots",
        }
        updates = {k: str(v).strip() for k, v in patch.items() if k in allowed and v is not None}
        if not updates:
            return self.get_profile()

        updates["updated_at"] = _utc_now()
        assignments = ", ".join(f"{col} = ?" for col in updates)
        values = list(updates.values())

        with self._lock:
            conn = self._connect()
            try:
                conn.execute(f"UPDATE agent_profile SET {assignments} WHERE id = 1", values)
                conn.commit()
            finally:
                self._close_if_transient(conn)
        return self.get_profile()

    # ------------------------------------------------------------------
    # Knowledge Base
    # ------------------------------------------------------------------
    def list_knowledge(self) -> list[dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute("SELECT * FROM knowledge_items ORDER BY id ASC").fetchall()
                return [dict(r) for r in rows]
            finally:
                self._close_if_transient(conn)

    def search_knowledge(self, query: str, limit: int = 3) -> list[dict[str, Any]]:
        stop_words = {
            "what", "are", "your", "the", "for", "and", "can", "you", "how",
            "is", "to", "in", "on", "of", "do", "we", "me", "my", "have", "about", "with",
        }
        raw_tokens = [
            tok.lower()
            for tok in "".join(ch if ch.isalnum() else " " for ch in query).split()
            if len(tok) >= 3 and tok.lower() not in stop_words
        ]
        tokens: list[str] = []
        for tok in raw_tokens:
            tokens.append(tok)
            if len(tok) > 4 and tok.endswith("s"):
                tokens.append(tok[:-1])

        items = self.list_knowledge()
        if not tokens:
            return items[:limit]

        scored: list[tuple[int, dict[str, Any]]] = []
        for item in items:
            haystack_title = f"{item['title']} {item['category']} {item['keywords']}".lower()
            haystack_body = item["content"].lower()
            score = 0
            for tok in tokens:
                if tok in haystack_title:
                    score += 3
                if tok in haystack_body:
                    score += 1
            if score > 0:
                scored.append((score, item))

        scored.sort(key=lambda pair: (-pair[0], pair[1]["id"]))
        return [item for _, item in scored[:limit]]

    def create_knowledge(self, title: str, content: str, category: str = "general", keywords: str = "") -> dict[str, Any]:
        now = _utc_now()
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute(
                    """
                    INSERT INTO knowledge_items (category, title, keywords, content, updated_at)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (category.strip() or "general", title.strip(), keywords.strip(), content.strip(), now),
                )
                conn.commit()
                row = conn.execute("SELECT * FROM knowledge_items WHERE id = ?", (cur.lastrowid,)).fetchone()
                return dict(row)
            finally:
                self._close_if_transient(conn)

    def update_knowledge(self, item_id: int, patch: dict[str, Any]) -> dict[str, Any] | None:
        allowed = {"category", "title", "keywords", "content"}
        updates = {k: str(v).strip() for k, v in patch.items() if k in allowed and v is not None}
        if updates:
            updates["updated_at"] = _utc_now()
            assignments = ", ".join(f"{col} = ?" for col in updates)
            with self._lock:
                conn = self._connect()
                try:
                    conn.execute(
                        f"UPDATE knowledge_items SET {assignments} WHERE id = ?",
                        [*updates.values(), item_id],
                    )
                    conn.commit()
                finally:
                    self._close_if_transient(conn)
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute("SELECT * FROM knowledge_items WHERE id = ?", (item_id,)).fetchone()
                return dict(row) if row else None
            finally:
                self._close_if_transient(conn)

    def delete_knowledge(self, item_id: int) -> bool:
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute("DELETE FROM knowledge_items WHERE id = ?", (item_id,))
                conn.commit()
                return cur.rowcount > 0
            finally:
                self._close_if_transient(conn)

    # ------------------------------------------------------------------
    # Built-in Local Appointment Calendar
    # ------------------------------------------------------------------
    def get_schedule_slots(self) -> list[str]:
        profile = self.get_profile()
        raw = str(profile.get("schedule_slots") or "")
        slots = [part.strip() for part in raw.split(",") if part.strip()]
        return slots if slots else list(DEFAULT_SLOTS)

    def list_local_services(self) -> list[dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute("SELECT * FROM local_services ORDER BY code ASC").fetchall()
                return [dict(r) for r in rows]
            finally:
                self._close_if_transient(conn)

    def upsert_local_service(
        self,
        code: str,
        name: str,
        price: float,
        duration_min: int = 45,
        capacity: int = 4,
    ) -> dict[str, Any]:
        clean_name = name.strip()
        if not clean_name:
            raise ValueError("Service name is required.")
        raw_code = code.strip() or clean_name
        clean_code = re.sub(r"[^A-Z0-9_]", "", raw_code.upper().replace(" ", "_"))[:16]
        if not clean_code:
            raise ValueError("Service code must contain letters or numbers.")
        if price < 0:
            raise ValueError("Price must be zero or greater.")
        if duration_min < 5:
            raise ValueError("Duration must be at least 5 minutes.")
        if capacity < 1:
            raise ValueError("Capacity must be at least 1.")

        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    INSERT INTO local_services (code, name, price, duration_min, capacity)
                    VALUES (?, ?, ?, ?, ?)
                    ON CONFLICT(code) DO UPDATE SET
                        name = excluded.name,
                        price = excluded.price,
                        duration_min = excluded.duration_min,
                        capacity = excluded.capacity
                    """,
                    (clean_code, clean_name, float(price), int(duration_min), int(capacity)),
                )
                conn.commit()
                row = conn.execute("SELECT * FROM local_services WHERE code = ?", (clean_code,)).fetchone()
                return dict(row)
            finally:
                self._close_if_transient(conn)

    def delete_local_service(self, code: str) -> bool:
        clean_code = code.strip()
        if not clean_code:
            return False
        with self._lock:
            conn = self._connect()
            try:
                count = conn.execute("SELECT COUNT(*) FROM local_services").fetchone()[0]
                if count <= 1:
                    raise ValueError("At least one service must remain configured.")
                cur = conn.execute("DELETE FROM local_services WHERE UPPER(code) = UPPER(?)", (clean_code,))
                conn.commit()
                return cur.rowcount > 0
            finally:
                self._close_if_transient(conn)

    def apply_business_template(self, template_id: str) -> dict[str, Any]:
        key = template_id.strip().lower()
        tpl = BUSINESS_TEMPLATES.get(key)
        if not tpl:
            available = ", ".join(BUSINESS_TEMPLATES.keys())
            raise ValueError(f"Unknown template '{template_id}'. Available: {available}.")

        now = _utc_now()
        greeting = (
            f"Hi, thank you for calling {tpl['business_name']}. This is {tpl['agent_name']}, "
            "an AI virtual assistant. Calls and transcripts may be logged to assist with your request. "
            "How can I help you today?"
        )
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    """
                    UPDATE agent_profile
                    SET agent_name = ?, business_name = ?, business_hours = ?, greeting = ?,
                        voice = ?, schedule_slots = ?, updated_at = ?
                    WHERE id = 1
                    """,
                    (
                        tpl["agent_name"],
                        tpl["business_name"],
                        tpl["business_hours"],
                        greeting,
                        tpl["voice"],
                        tpl["schedule_slots"],
                        now,
                    ),
                )
                conn.execute("DELETE FROM local_services")
                for code, name, price, duration_min, capacity in tpl["services"]:
                    conn.execute(
                        """
                        INSERT INTO local_services (code, name, price, duration_min, capacity)
                        VALUES (?, ?, ?, ?, ?)
                        """,
                        (code, name, price, duration_min, capacity),
                    )
                conn.execute("DELETE FROM knowledge_items")
                for category, title, keywords, content in tpl["knowledge"]:
                    conn.execute(
                        """
                        INSERT INTO knowledge_items (category, title, keywords, content, updated_at)
                        VALUES (?, ?, ?, ?, ?)
                        """,
                        (category, title, keywords, content, now),
                    )
                conn.commit()
            finally:
                self._close_if_transient(conn)

        return {
            "template_id": key,
            "profile": self.get_profile(),
            "services": self.list_local_services(),
            "slots": self.get_schedule_slots(),
            "knowledge": self.list_knowledge(),
        }

    def _resolve_service(self, conn: sqlite3.Connection, service_query: str) -> dict[str, Any] | None:
        services = [dict(r) for r in conn.execute("SELECT * FROM local_services").fetchall()]
        if not services:
            return None
        if not service_query.strip():
            return services[0]
        q = service_query.strip().lower()
        for svc in services:
            if q == svc["code"].lower() or q == svc["name"].lower():
                return svc
        for svc in services:
            if q in svc["code"].lower() or q in svc["name"].lower() or svc["code"].lower() in q:
                return svc

        stop_words = {"the", "and", "for", "with"}
        q_tokens = [tok for tok in re.findall(r"[a-z0-9]+", q) if len(tok) >= 3 and tok not in stop_words]
        if q_tokens:
            scored: list[tuple[int, dict[str, Any]]] = []
            for svc in services:
                hay = f"{svc['code']} {svc['name']}".lower()
                score = sum(1 for tok in q_tokens if tok in hay)
                if score > 0:
                    scored.append((score, svc))
            if scored:
                scored.sort(key=lambda pair: -pair[0])
                return scored[0][1]

        generic_nouns = {
            "meeting", "appointment", "appointments", "slot", "slots", "session",
            "visit", "call", "booking", "book", "general", "consultation",
            "consult", "checkup", "service",
        }
        alpha_tokens = [tok for tok in re.findall(r"[a-z]+", q) if tok not in stop_words]
        if alpha_tokens and all(tok in generic_nouns for tok in alpha_tokens):
            for svc in services:
                name_low = svc["name"].lower()
                if any(k in name_low for k in ("consult", "checkup", "discovery", "exam")):
                    return svc
            return services[0]
        return None

    def _normalize_day(self, day_query: str) -> str | None:
        if not day_query.strip():
            return None
        q = day_query.strip().lower()
        if "today" in q:
            today_name = datetime.now().strftime("%A")
            return today_name if today_name in DEFAULT_DAYS else None
        if "tomorrow" in q:
            from datetime import timedelta

            tmr_name = (datetime.now() + timedelta(days=1)).strftime("%A")
            return tmr_name if tmr_name in DEFAULT_DAYS else None
        iso_match = re.search(r"\b(\d{4}-\d{2}-\d{2})\b", q)
        if iso_match:
            try:
                dt = datetime.strptime(iso_match.group(1), "%Y-%m-%d")
                dt_name = dt.strftime("%A")
                return dt_name if dt_name in DEFAULT_DAYS else None
            except ValueError:
                pass
        for d in DEFAULT_DAYS:
            if re.search(rf"\b{d[:3].lower()}[a-z]*\b", q):
                return d
        return None

    def _normalize_slot(self, slot_query: str, active_slots: list[str]) -> str | None:
        clean = slot_query.strip()
        if not clean:
            return None
        if clean in active_slots:
            return clean
        low = clean.lower()
        tm = re.search(r"\b(\d{1,2})(?::(\d{2}))?\s*(am|pm)?\b", low)
        if tm:
            hr = int(tm.group(1))
            mins = tm.group(2) or "00"
            mer = tm.group(3)
            if mer == "pm" and hr < 12:
                hr += 12
            elif mer == "am" and hr == 12:
                hr = 0
            elif not mer and 1 <= hr <= 6:
                pm_prefix = f"{hr + 12:02d}:"
                if any(s.startswith(pm_prefix) for s in active_slots):
                    hr += 12
            cand = f"{hr:02d}:{mins}"
            if cand in active_slots:
                return cand
            hr_prefix = f"{hr:02d}:"
            for candidate in active_slots:
                if candidate.startswith(hr_prefix):
                    return candidate
        if "morning" in low:
            for candidate in active_slots:
                if candidate < "12:00":
                    return candidate
        if "afternoon" in low or "midday" in low or "noon" in low:
            for candidate in active_slots:
                if "12:00" <= candidate < "16:00":
                    return candidate
        if "evening" in low:
            for candidate in active_slots:
                if candidate >= "16:00":
                    return candidate
        return None

    def check_local_availability(self, service: str = "", day: str = "") -> dict[str, Any]:
        norm_day = self._normalize_day(day) if day else None
        days_to_check = (norm_day,) if norm_day else DEFAULT_DAYS
        active_slots = self.get_schedule_slots()

        with self._lock:
            conn = self._connect()
            try:
                all_services = [dict(r) for r in conn.execute("SELECT * FROM local_services").fetchall()]
                svc = self._resolve_service(conn, service) if service else None
                services = [svc] if svc else all_services
                if service and not svc:
                    names = ", ".join(s["name"] for s in all_services) or "none"
                    return {
                        "ok": False,
                        "error": f"Unknown service '{service}'. Available services: {names}.",
                        "slots": [],
                    }

                booked_rows = conn.execute(
                    """
                    SELECT service_code, day, slot, COUNT(*) as cnt
                    FROM local_appointments
                    WHERE status != 'CANCELLED'
                    GROUP BY service_code, day, slot
                    """
                ).fetchall()
                counts = {(r["service_code"], r["day"], r["slot"]): int(r["cnt"]) for r in booked_rows}

                open_slots: list[dict[str, Any]] = []
                for s in services:
                    for d in days_to_check:
                        if not d:
                            continue
                        for sl in active_slots:
                            used = counts.get((s["code"], d, sl), 0)
                            remaining = int(s["capacity"]) - used
                            if remaining > 0:
                                open_slots.append(
                                    {
                                        "service_code": s["code"],
                                        "service_name": s["name"],
                                        "day": d,
                                        "slot": sl,
                                        "price": s["price"],
                                        "spots_left": remaining,
                                    }
                                )
                return {"ok": True, "slots": open_slots[:12], "total_open": len(open_slots)}
            finally:
                self._close_if_transient(conn)

    def book_local_appointment(
        self,
        customer_name: str,
        customer_phone: str,
        service: str,
        day: str,
        slot: str,
        customer_email: str = "",
        notes: str = "",
    ) -> dict[str, Any]:
        norm_day = self._normalize_day(day)
        if not norm_day:
            return {"ok": False, "error": f"We are open Monday through Saturday. '{day}' is not an available day."}

        active_slots = self.get_schedule_slots()
        clean_slot = self._normalize_slot(slot, active_slots)
        if not clean_slot:
            return {
                "ok": False,
                "error": f"Slot '{slot}' is unavailable. Standard start times are {', '.join(active_slots)}.",
            }

        with self._lock:
            conn = self._connect()
            try:
                svc = self._resolve_service(conn, service)
                if not svc:
                    all_services = [dict(r) for r in conn.execute("SELECT * FROM local_services").fetchall()]
                    names = ", ".join(s["name"] for s in all_services) or "none"
                    return {
                        "ok": False,
                        "error": f"Unknown service '{service}'. Available services: {names}.",
                    }

                used = conn.execute(
                    """
                    SELECT COUNT(*) FROM local_appointments
                    WHERE service_code = ? AND day = ? AND slot = ? AND status != 'CANCELLED'
                    """,
                    (svc["code"], norm_day, clean_slot),
                ).fetchone()[0]
                if used >= int(svc["capacity"]):
                    return {
                        "ok": False,
                        "error": f"{svc['name']} on {norm_day} at {clean_slot} is fully booked.",
                    }

                dup = conn.execute(
                    """
                    SELECT confirmation_code FROM local_appointments
                    WHERE LOWER(customer_name) = LOWER(?) AND day = ? AND slot = ? AND status != 'CANCELLED'
                    """,
                    (customer_name.strip(), norm_day, clean_slot),
                ).fetchone()
                if dup:
                    return {
                        "ok": False,
                        "error": f"{customer_name} already has booking {dup['confirmation_code']} on {norm_day} at {clean_slot}.",
                    }

                next_num = 1001 + conn.execute("SELECT COUNT(*) FROM local_appointments").fetchone()[0]
                code = f"APT-{next_num}"
                now = _utc_now()
                cur = conn.execute(
                    """
                    INSERT INTO local_appointments (
                        confirmation_code, customer_name, customer_phone, customer_email,
                        service_code, service_name, day, slot, notes, status, created_at, updated_at
                    ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, 'BOOKED', ?, ?)
                    """,
                    (
                        code,
                        customer_name.strip(),
                        customer_phone.strip(),
                        customer_email.strip(),
                        svc["code"],
                        svc["name"],
                        norm_day,
                        clean_slot,
                        notes.strip(),
                        now,
                        now,
                    ),
                )
                conn.commit()
                row = conn.execute("SELECT * FROM local_appointments WHERE id = ?", (cur.lastrowid,)).fetchone()
                return {"ok": True, "appointment": dict(row)}
            finally:
                self._close_if_transient(conn)

    def reschedule_local_appointment(self, confirmation_code: str, new_day: str, new_slot: str) -> dict[str, Any]:
        norm_day = self._normalize_day(new_day)
        if not norm_day:
            return {"ok": False, "error": f"'{new_day}' is not a valid business day (Monday to Saturday)."}

        active_slots = self.get_schedule_slots()
        clean_slot = self._normalize_slot(new_slot, active_slots)
        if not clean_slot:
            return {"ok": False, "error": f"Invalid slot '{new_slot}'. Available times: {', '.join(active_slots)}."}

        with self._lock:
            conn = self._connect()
            try:
                existing = conn.execute(
                    "SELECT * FROM local_appointments WHERE UPPER(confirmation_code) = UPPER(?)",
                    (confirmation_code.strip(),),
                ).fetchone()
                if not existing:
                    return {"ok": False, "error": f"No appointment found with code {confirmation_code}."}
                if existing["status"] == "CANCELLED":
                    return {"ok": False, "error": f"Appointment {confirmation_code} was already cancelled."}

                svc = conn.execute(
                    "SELECT * FROM local_services WHERE code = ?", (existing["service_code"],)
                ).fetchone()
                cap = int(svc["capacity"]) if svc else 4
                used = conn.execute(
                    """
                    SELECT COUNT(*) FROM local_appointments
                    WHERE service_code = ? AND day = ? AND slot = ? AND status != 'CANCELLED' AND id != ?
                    """,
                    (existing["service_code"], norm_day, clean_slot, existing["id"]),
                ).fetchone()[0]
                if used >= cap:
                    return {"ok": False, "error": f"{existing['service_name']} on {norm_day} at {clean_slot} is full."}

                now = _utc_now()
                conn.execute(
                    """
                    UPDATE local_appointments
                    SET day = ?, slot = ?, status = 'RESCHEDULED', updated_at = ?
                    WHERE id = ?
                    """,
                    (norm_day, clean_slot, now, existing["id"]),
                )
                conn.commit()
                updated = conn.execute("SELECT * FROM local_appointments WHERE id = ?", (existing["id"],)).fetchone()
                return {"ok": True, "appointment": dict(updated)}
            finally:
                self._close_if_transient(conn)

    def cancel_local_appointment(self, confirmation_code: str) -> dict[str, Any]:
        with self._lock:
            conn = self._connect()
            try:
                existing = conn.execute(
                    "SELECT * FROM local_appointments WHERE UPPER(confirmation_code) = UPPER(?)",
                    (confirmation_code.strip(),),
                ).fetchone()
                if not existing:
                    return {"ok": False, "error": f"No appointment found with code {confirmation_code}."}
                if existing["status"] == "CANCELLED":
                    return {"ok": False, "error": f"Appointment {confirmation_code} is already cancelled."}

                now = _utc_now()
                conn.execute(
                    "UPDATE local_appointments SET status = 'CANCELLED', updated_at = ? WHERE id = ?",
                    (now, existing["id"]),
                )
                conn.commit()
                updated = conn.execute("SELECT * FROM local_appointments WHERE id = ?", (existing["id"],)).fetchone()
                return {"ok": True, "appointment": dict(updated)}
            finally:
                self._close_if_transient(conn)

    def lookup_local_appointments(
        self,
        customer_phone: str = "",
        customer_name: str = "",
        confirmation_code: str = "",
    ) -> list[dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                clauses = ["status != 'CANCELLED'"]
                params: list[Any] = []
                if confirmation_code.strip():
                    clauses.append("UPPER(confirmation_code) = UPPER(?)")
                    params.append(confirmation_code.strip())
                if customer_phone.strip():
                    digits = "".join(ch for ch in customer_phone if ch.isdigit())
                    if digits:
                        clauses.append("REPLACE(REPLACE(REPLACE(customer_phone, '+', ''), '-', ''), ' ', '') LIKE ?")
                        params.append(f"%{digits[-7:]}%")
                if customer_name.strip():
                    clauses.append("LOWER(customer_name) LIKE ?")
                    params.append(f"%{customer_name.strip().lower()}%")

                where_sql = " AND ".join(clauses)
                rows = conn.execute(
                    f"SELECT * FROM local_appointments WHERE {where_sql} ORDER BY id DESC",
                    params,
                ).fetchall()
                return [dict(r) for r in rows]
            finally:
                self._close_if_transient(conn)

    def list_local_appointments(self, status: str = "") -> list[dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                if status.strip():
                    rows = conn.execute(
                        "SELECT * FROM local_appointments WHERE UPPER(status) = UPPER(?) ORDER BY id DESC",
                        (status.strip(),),
                    ).fetchall()
                else:
                    rows = conn.execute("SELECT * FROM local_appointments ORDER BY id DESC").fetchall()
                return [dict(r) for r in rows]
            finally:
                self._close_if_transient(conn)

    # ------------------------------------------------------------------
    # Calls & Transcripts
    # ------------------------------------------------------------------
    def start_call(
        self,
        call_sid: str,
        channel: str,
        direction: str = "inbound",
        caller_number: str = "",
        to_number: str = "",
    ) -> dict[str, Any]:
        now = _utc_now()
        with self._lock:
            conn = self._connect()
            try:
                existing = conn.execute("SELECT * FROM calls WHERE call_sid = ?", (call_sid,)).fetchone()
                if existing is None:
                    conn.execute(
                        """
                        INSERT INTO calls (
                            call_sid, channel, direction, caller_number, to_number, status, started_at
                        ) VALUES (?, ?, ?, ?, ?, 'in-progress', ?)
                        """,
                        (call_sid, channel, direction, caller_number, to_number, now),
                    )
                    conn.commit()
                row = conn.execute("SELECT * FROM calls WHERE call_sid = ?", (call_sid,)).fetchone()
                return dict(row)
            finally:
                self._close_if_transient(conn)

    def append_call_message(
        self,
        call_sid: str,
        role: str,
        content: str,
        tool_name: str = "",
        tool_args: dict[str, Any] | None = None,
        channel: str = "twilio_gather",
    ) -> None:
        now = _utc_now()
        args_json = json.dumps(tool_args) if tool_args else ""
        with self._lock:
            conn = self._connect()
            try:
                exists = conn.execute("SELECT 1 FROM calls WHERE call_sid = ?", (call_sid,)).fetchone()
                if not exists:
                    conn.execute(
                        """
                        INSERT INTO calls (call_sid, channel, status, started_at)
                        VALUES (?, ?, 'in-progress', ?)
                        """,
                        (call_sid, channel, now),
                    )
                conn.execute(
                    """
                    INSERT INTO call_messages (call_sid, role, content, tool_name, tool_args_json, created_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (call_sid, role, content, tool_name, args_json, now),
                )
                conn.commit()
            finally:
                self._close_if_transient(conn)

    def update_call_outcome(
        self,
        call_sid: str,
        outcome: str | None = None,
        summary: str | None = None,
        status: str | None = None,
    ) -> None:
        fields: list[str] = []
        values: list[Any] = []
        if outcome:
            fields.append("outcome = ?")
            values.append(outcome)
        if summary:
            fields.append("summary = ?")
            values.append(summary)
        if status:
            fields.append("status = ?")
            values.append(status)
        if not fields:
            return
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    f"UPDATE calls SET {', '.join(fields)} WHERE call_sid = ?",
                    [*values, call_sid],
                )
                conn.commit()
            finally:
                self._close_if_transient(conn)

    def end_call(self, call_sid: str, status: str = "completed", summary: str = "") -> None:
        now_dt = datetime.now(timezone.utc).replace(microsecond=0)
        now_str = now_dt.isoformat()
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute("SELECT * FROM calls WHERE call_sid = ?", (call_sid,)).fetchone()
                if not row:
                    return
                duration_sec = 0
                try:
                    started_dt = datetime.fromisoformat(row["started_at"])
                    duration_sec = max(0, int((now_dt - started_dt).total_seconds()))
                except ValueError:
                    duration_sec = 0

                auto_summary = summary.strip() or row["summary"]
                if not auto_summary:
                    msgs = conn.execute(
                        "SELECT role, content FROM call_messages WHERE call_sid = ? AND role IN ('user', 'assistant') ORDER BY id ASC",
                        (call_sid,),
                    ).fetchall()
                    user_turns = [m["content"] for m in msgs if m["role"] == "user"]
                    if user_turns:
                        first_req = user_turns[0][:90]
                        auto_summary = f"Caller asked: \"{first_req}\" ({len(user_turns)} caller turns, outcome: {row['outcome']})."
                    else:
                        auto_summary = "Call connected without spoken turns."

                conn.execute(
                    """
                    UPDATE calls
                    SET status = ?, ended_at = ?, duration_sec = ?, summary = ?
                    WHERE call_sid = ?
                    """,
                    (status, now_str, duration_sec, auto_summary, call_sid),
                )
                conn.commit()
            finally:
                self._close_if_transient(conn)

    def list_calls(self, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                rows = conn.execute(
                    """
                    SELECT c.*,
                           (SELECT COUNT(*) FROM call_messages m WHERE m.call_sid = c.call_sid) AS message_count
                    FROM calls c
                    ORDER BY c.started_at DESC
                    LIMIT ?
                    """,
                    (limit,),
                ).fetchall()
                return [dict(r) for r in rows]
            finally:
                self._close_if_transient(conn)

    def get_call(self, call_sid: str) -> dict[str, Any] | None:
        with self._lock:
            conn = self._connect()
            try:
                call_row = conn.execute("SELECT * FROM calls WHERE call_sid = ?", (call_sid,)).fetchone()
                if not call_row:
                    return None
                msg_rows = conn.execute(
                    "SELECT * FROM call_messages WHERE call_sid = ? ORDER BY id ASC",
                    (call_sid,),
                ).fetchall()
                result = dict(call_row)
                messages = []
                for m in msg_rows:
                    md = dict(m)
                    if md["tool_args_json"]:
                        try:
                            md["tool_args"] = json.loads(md["tool_args_json"])
                        except json.JSONDecodeError:
                            md["tool_args"] = {}
                    else:
                        md["tool_args"] = {}
                    messages.append(md)
                result["messages"] = messages
                return result
            finally:
                self._close_if_transient(conn)

    def delete_call(self, call_sid: str) -> bool:
        with self._lock:
            conn = self._connect()
            try:
                conn.execute("DELETE FROM call_messages WHERE call_sid = ?", (call_sid,))
                cur = conn.execute("DELETE FROM calls WHERE call_sid = ?", (call_sid,))
                conn.commit()
                return cur.rowcount > 0
            finally:
                self._close_if_transient(conn)

    # ------------------------------------------------------------------
    # Callbacks & Messages
    # ------------------------------------------------------------------
    def create_callback(
        self,
        call_sid: str,
        caller_name: str,
        caller_phone: str,
        reason: str,
        urgency: str = "normal",
    ) -> dict[str, Any]:
        now = _utc_now()
        norm_urgency = urgency.strip().lower() if urgency.strip().lower() in {"low", "normal", "high", "urgent"} else "normal"
        with self._lock:
            conn = self._connect()
            try:
                cur = conn.execute(
                    """
                    INSERT INTO callback_requests (call_sid, caller_name, caller_phone, reason, urgency, status, created_at)
                    VALUES (?, ?, ?, ?, ?, 'PENDING', ?)
                    """,
                    (call_sid, caller_name.strip(), caller_phone.strip(), reason.strip(), norm_urgency, now),
                )
                conn.commit()
                row = conn.execute("SELECT * FROM callback_requests WHERE id = ?", (cur.lastrowid,)).fetchone()
                return dict(row)
            finally:
                self._close_if_transient(conn)

    def list_callbacks(self, status: str = "") -> list[dict[str, Any]]:
        with self._lock:
            conn = self._connect()
            try:
                if status.strip():
                    rows = conn.execute(
                        "SELECT * FROM callback_requests WHERE UPPER(status) = UPPER(?) ORDER BY id DESC",
                        (status.strip(),),
                    ).fetchall()
                else:
                    rows = conn.execute("SELECT * FROM callback_requests ORDER BY id DESC").fetchall()
                return [dict(r) for r in rows]
            finally:
                self._close_if_transient(conn)

    def update_callback_status(self, callback_id: int, status: str) -> dict[str, Any] | None:
        with self._lock:
            conn = self._connect()
            try:
                conn.execute(
                    "UPDATE callback_requests SET status = ? WHERE id = ?",
                    (status.strip().upper(), callback_id),
                )
                conn.commit()
                row = conn.execute("SELECT * FROM callback_requests WHERE id = ?", (callback_id,)).fetchone()
                return dict(row) if row else None
            finally:
                self._close_if_transient(conn)

    # ------------------------------------------------------------------
    # Dashboard Analytics
    # ------------------------------------------------------------------
    def get_stats(self) -> dict[str, Any]:
        with self._lock:
            conn = self._connect()
            try:
                total_calls = conn.execute("SELECT COUNT(*) FROM calls").fetchone()[0]
                active_calls = conn.execute("SELECT COUNT(*) FROM calls WHERE status = 'in-progress'").fetchone()[0]
                avg_dur = conn.execute(
                    "SELECT COALESCE(AVG(duration_sec), 0) FROM calls WHERE status = 'completed'"
                ).fetchone()[0]
                active_bookings = conn.execute(
                    "SELECT COUNT(*) FROM local_appointments WHERE status != 'CANCELLED'"
                ).fetchone()[0]
                pending_callbacks = conn.execute(
                    "SELECT COUNT(*) FROM callback_requests WHERE status = 'PENDING'"
                ).fetchone()[0]
                kb_count = conn.execute("SELECT COUNT(*) FROM knowledge_items").fetchone()[0]

                channels = {
                    r["channel"]: r["cnt"]
                    for r in conn.execute("SELECT channel, COUNT(*) AS cnt FROM calls GROUP BY channel").fetchall()
                }
                outcomes = {
                    r["outcome"]: r["cnt"]
                    for r in conn.execute("SELECT outcome, COUNT(*) AS cnt FROM calls GROUP BY outcome").fetchall()
                }
                return {
                    "total_calls": total_calls,
                    "active_calls": active_calls,
                    "avg_duration_sec": round(float(avg_dur), 1),
                    "active_bookings": active_bookings,
                    "pending_callbacks": pending_callbacks,
                    "knowledge_items": kb_count,
                    "channels": channels,
                    "outcomes": outcomes,
                }
            finally:
                self._close_if_transient(conn)

    # ------------------------------------------------------------------
    # Cost-Cap Accounting & Privacy / Retention Controls
    # ------------------------------------------------------------------
    def count_outbound_calls_since(self, since_iso: str) -> int:
        with self._lock:
            conn = self._connect()
            try:
                row = conn.execute(
                    """
                    SELECT COUNT(*) FROM calls
                    WHERE direction = 'outbound'
                      AND channel != 'simulated_outbound'
                      AND started_at >= ?
                    """,
                    (since_iso,),
                ).fetchone()
                return int(row[0]) if row else 0
            finally:
                self._close_if_transient(conn)

    def purge_expired_data(self, retention_days: int) -> dict[str, int]:
        days = max(1, int(retention_days))
        cutoff = (datetime.now(timezone.utc).replace(microsecond=0) - timedelta(days=days)).isoformat()
        with self._lock:
            conn = self._connect()
            try:
                old_sids = [
                    r["call_sid"]
                    for r in conn.execute("SELECT call_sid FROM calls WHERE started_at < ?", (cutoff,)).fetchall()
                ]
                msg_cur = conn.execute("DELETE FROM call_messages WHERE created_at < ?", (cutoff,))
                if old_sids:
                    placeholders = ", ".join("?" for _ in old_sids)
                    conn.execute(f"DELETE FROM call_messages WHERE call_sid IN ({placeholders})", old_sids)
                call_cur = conn.execute("DELETE FROM calls WHERE started_at < ?", (cutoff,))
                cb_cur = conn.execute("DELETE FROM callback_requests WHERE created_at < ?", (cutoff,))
                conn.commit()
                return {
                    "deleted_calls": int(call_cur.rowcount or 0),
                    "deleted_messages": int(msg_cur.rowcount or 0),
                    "deleted_callbacks": int(cb_cur.rowcount or 0),
                }
            finally:
                self._close_if_transient(conn)

    def delete_caller_data(self, phone: str = "", call_sid: str = "") -> dict[str, int]:
        clean_phone = phone.strip()
        clean_sid = call_sid.strip()
        if not clean_phone and not clean_sid:
            raise ValueError("Provide phone or call_sid to delete caller data.")

        digits = "".join(ch for ch in clean_phone if ch.isdigit())
        deleted_calls = 0
        deleted_messages = 0
        deleted_callbacks = 0
        deleted_appointments = 0

        with self._lock:
            conn = self._connect()
            try:
                target_sids: set[str] = set()
                if clean_sid:
                    target_sids.add(clean_sid)
                if digits:
                    rows = conn.execute(
                        """
                        SELECT call_sid FROM calls
                        WHERE REPLACE(REPLACE(REPLACE(REPLACE(caller_number, '+', ''), '-', ''), ' ', ''), ')', '') LIKE ?
                           OR REPLACE(REPLACE(REPLACE(REPLACE(to_number, '+', ''), '-', ''), ' ', ''), ')', '') LIKE ?
                        """,
                        (f"%{digits[-7:]}%", f"%{digits[-7:]}%"),
                    ).fetchall()
                    for r in rows:
                        target_sids.add(r["call_sid"])

                if target_sids:
                    placeholders = ", ".join("?" for _ in target_sids)
                    sid_tuple = tuple(target_sids)
                    m_cur = conn.execute(f"DELETE FROM call_messages WHERE call_sid IN ({placeholders})", sid_tuple)
                    deleted_messages += int(m_cur.rowcount or 0)
                    c_cur = conn.execute(f"DELETE FROM calls WHERE call_sid IN ({placeholders})", sid_tuple)
                    deleted_calls += int(c_cur.rowcount or 0)
                    cb_cur = conn.execute(f"DELETE FROM callback_requests WHERE call_sid IN ({placeholders})", sid_tuple)
                    deleted_callbacks += int(cb_cur.rowcount or 0)

                if digits:
                    like_digits = f"%{digits[-7:]}%"
                    cb_p_cur = conn.execute(
                        "DELETE FROM callback_requests WHERE REPLACE(REPLACE(REPLACE(caller_phone, '+', ''), '-', ''), ' ', '') LIKE ?",
                        (like_digits,),
                    )
                    deleted_callbacks += int(cb_p_cur.rowcount or 0)
                    apt_cur = conn.execute(
                        "DELETE FROM local_appointments WHERE REPLACE(REPLACE(REPLACE(customer_phone, '+', ''), '-', ''), ' ', '') LIKE ?",
                        (like_digits,),
                    )
                    deleted_appointments += int(apt_cur.rowcount or 0)

                conn.commit()
                return {
                    "deleted_calls": deleted_calls,
                    "deleted_messages": deleted_messages,
                    "deleted_callbacks": deleted_callbacks,
                    "deleted_appointments": deleted_appointments,
                }
            finally:
                self._close_if_transient(conn)
