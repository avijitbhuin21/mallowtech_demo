"""SQLite-backed reservation CRUD. PII (name, email) is masked on read paths."""

import logging
import secrets
import sqlite3
from contextlib import contextmanager
from datetime import date, datetime, timezone
from pathlib import Path
from typing import Iterator, Optional

import config
import email_service

log = logging.getLogger(__name__)


def _db_path() -> str:
    Path(config.DB_PATH).parent.mkdir(parents=True, exist_ok=True)
    return config.DB_PATH


@contextmanager
def _conn() -> Iterator[sqlite3.Connection]:
    c = sqlite3.connect(_db_path())
    c.row_factory = sqlite3.Row
    try:
        yield c
        c.commit()
    finally:
        c.close()


def init_db() -> None:
    with _conn() as c:
        c.execute(
            """
            CREATE TABLE IF NOT EXISTS reservations (
                id TEXT PRIMARY KEY,
                guest_name TEXT NOT NULL,
                email TEXT NOT NULL,
                check_in TEXT NOT NULL,
                check_out TEXT NOT NULL,
                room_type TEXT NOT NULL,
                status TEXT NOT NULL DEFAULT 'confirmed',
                created_at TEXT NOT NULL
            )
            """
        )


def _gen_id() -> str:
    return f"RSV-{secrets.token_hex(3).upper()}"


def _mask_email(email: str) -> str:
    if "@" not in email:
        return "***"
    local, _, domain = email.partition("@")
    visible = local[:2] if len(local) > 2 else local[:1]
    return f"{visible}***@{domain}"


def _mask_name(name: str) -> str:
    parts = name.split()
    if not parts:
        return "***"
    return " ".join(p[0] + "***" if len(p) > 1 else p for p in parts)


def _row_to_public(row: sqlite3.Row) -> dict:
    # What we expose to the model and the user. PII is masked.
    return {
        "reservation_id": row["id"],
        "guest_name": _mask_name(row["guest_name"]),
        "email": _mask_email(row["email"]),
        "check_in": row["check_in"],
        "check_out": row["check_out"],
        "room_type": row["room_type"],
        "status": row["status"],
    }


def _validate_date(s: str, name: str) -> str:
    try:
        return date.fromisoformat(s).isoformat()
    except (ValueError, TypeError):
        raise ValueError(f"{name} must be an ISO date YYYY-MM-DD")


def create_reservation(
    guest_name: str,
    email: str,
    check_in: str,
    check_out: str,
    room_type: str,
) -> dict:
    if not guest_name or not guest_name.strip():
        raise ValueError("guest_name is required")
    email = (email or "").strip().lower()
    if "@" not in email or "." not in email.split("@")[-1]:
        raise ValueError("email looks invalid")
    ci = _validate_date(check_in, "check_in")
    co = _validate_date(check_out, "check_out")
    if date.fromisoformat(co) <= date.fromisoformat(ci):
        raise ValueError("check_out must be after check_in")
    if not room_type or not room_type.strip():
        raise ValueError("room_type is required")

    rid = _gen_id()
    now = datetime.now(timezone.utc).isoformat()
    with _conn() as c:
        c.execute(
            "INSERT INTO reservations VALUES (?, ?, ?, ?, ?, ?, 'confirmed', ?)",
            (rid, guest_name.strip(), email, ci, co, room_type.strip(), now),
        )
        row = c.execute("SELECT * FROM reservations WHERE id = ?", (rid,)).fetchone()
    log.info("Created reservation %s", rid)
    email_service.notify_reservation_confirmed(
        guest_name=guest_name.strip(),
        email=email,
        reservation_id=rid,
        room_type=room_type.strip(),
        check_in=ci,
        check_out=co,
    )
    return _row_to_public(row)


def get_reservations_by_email(email: str) -> list[dict]:
    email = (email or "").strip().lower()
    if not email:
        return []
    with _conn() as c:
        rows = c.execute(
            "SELECT * FROM reservations WHERE LOWER(email) = ? AND status = 'confirmed'",
            (email,),
        ).fetchall()
    log.info("Email lookup: %d confirmed reservation(s) found", len(rows))
    return [_row_to_public(row) for row in rows]


def get_reservation(reservation_id: str) -> Optional[dict]:
    rid = (reservation_id or "").strip().upper()
    if not rid:
        return None
    with _conn() as c:
        row = c.execute("SELECT * FROM reservations WHERE id = ?", (rid,)).fetchone()
    if not row:
        return None
    log.info("Read reservation %s", rid)
    return _row_to_public(row)


def cancel_reservation(reservation_id: str) -> Optional[dict]:
    rid = (reservation_id or "").strip().upper()
    if not rid:
        return None
    with _conn() as c:
        row = c.execute("SELECT * FROM reservations WHERE id = ?", (rid,)).fetchone()
        if not row:
            return None
        if row["status"] != "cancelled":
            c.execute("UPDATE reservations SET status = 'cancelled' WHERE id = ?", (rid,))
        row = c.execute("SELECT * FROM reservations WHERE id = ?", (rid,)).fetchone()
    log.info("Cancelled reservation %s", rid)
    email_service.notify_reservation_cancelled(
        guest_name=row["guest_name"],
        email=row["email"],
        reservation_id=rid,
        room_type=row["room_type"],
        check_in=row["check_in"],
        check_out=row["check_out"],
    )
    return _row_to_public(row)
