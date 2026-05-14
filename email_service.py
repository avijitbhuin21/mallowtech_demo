"""Brevo transactional email notifications for reservation events."""

import logging

import requests

import config

log = logging.getLogger(__name__)

_API_URL = "https://api.brevo.com/v3/smtp/email"


def _sender() -> dict:
    return {"name": config.HOTEL_NAME, "email": config.BREVO_SENDER_EMAIL}


def _post(payload: dict) -> None:
    if not config.BREVO_API_KEY or not config.BREVO_SENDER_EMAIL:
        log.warning("Brevo not configured; skipping email")
        return
    resp = requests.post(
        _API_URL,
        headers={
            "api-key": config.BREVO_API_KEY,
            "content-type": "application/json",
            "accept": "application/json",
        },
        json=payload,
        timeout=10,
    )
    resp.raise_for_status()


def _wrap(body: str, is_admin: bool = False) -> str:
    hotel = config.HOTEL_NAME
    footer = (
        "<p style='color:#888;font-size:12px;margin-top:24px;'>This is an automated notification from the reservations system.</p>"
        if is_admin else
        f"<p style='margin-top:24px;'>Thank you for choosing <strong>{hotel}</strong>. We look forward to welcoming you.</p>"
        f"<p style='color:#888;font-size:12px;margin-top:8px;'>This email was sent by {hotel}. If you have questions, please reply to this email.</p>"
    )
    return f"""
<div style="font-family:ui-sans-serif,system-ui,sans-serif;max-width:560px;margin:0 auto;color:#0a0a0a;">
  <div style="border-bottom:2px solid #0a0a0a;padding-bottom:12px;margin-bottom:24px;">
    <h2 style="margin:0;font-size:20px;letter-spacing:-0.01em;">{hotel}</h2>
  </div>
  {body}
  {footer}
</div>"""


def _details_table(rows: list[tuple[str, str]]) -> str:
    cells = "".join(
        f"<tr><td style='padding:6px 16px 6px 0;color:#737373;white-space:nowrap;'>{k}</td>"
        f"<td style='padding:6px 0;font-weight:500;'>{v}</td></tr>"
        for k, v in rows
    )
    return f"<table style='border-collapse:collapse;margin:12px 0;'>{cells}</table>"


def _confirmed_html(guest_name: str, reservation_id: str, room_type: str, check_in: str, check_out: str) -> str:
    table = _details_table([
        ("Reservation ID", reservation_id),
        ("Room", room_type.title()),
        ("Check-in", check_in),
        ("Check-out", check_out),
    ])
    body = f"""
    <p>Hi <strong>{guest_name}</strong>,</p>
    <p>Your reservation is <strong>confirmed</strong>. Here are your booking details:</p>
    {table}
    <p style='font-size:13px;color:#737373;'>Keep your reservation ID safe — you will need it to view or cancel your booking.</p>"""
    return _wrap(body)


def _cancelled_html(guest_name: str, reservation_id: str, room_type: str, check_in: str, check_out: str) -> str:
    table = _details_table([
        ("Reservation ID", reservation_id),
        ("Room", room_type.title()),
        ("Check-in", check_in),
        ("Check-out", check_out),
    ])
    body = f"""
    <p>Hi <strong>{guest_name}</strong>,</p>
    <p>Your reservation <strong>{reservation_id}</strong> has been <strong>cancelled</strong>.</p>
    {table}
    <p style='font-size:13px;color:#737373;'>If this was a mistake or you'd like to make a new booking, please get in touch.</p>"""
    return _wrap(body)


def _admin_confirmed_html(guest_name: str, email: str, reservation_id: str, room_type: str, check_in: str, check_out: str) -> str:
    table = _details_table([
        ("Reservation ID", reservation_id),
        ("Guest", guest_name),
        ("Email", email),
        ("Room", room_type.title()),
        ("Check-in", check_in),
        ("Check-out", check_out),
    ])
    body = f"<p><strong>New reservation created.</strong></p>{table}"
    return _wrap(body, is_admin=True)


def _admin_cancelled_html(guest_name: str, email: str, reservation_id: str, room_type: str, check_in: str, check_out: str) -> str:
    table = _details_table([
        ("Reservation ID", reservation_id),
        ("Guest", guest_name),
        ("Email", email),
        ("Room", room_type.title()),
        ("Check-in", check_in),
        ("Check-out", check_out),
    ])
    body = f"<p><strong>Reservation cancelled.</strong></p>{table}"
    return _wrap(body, is_admin=True)


def notify_reservation_confirmed(
    guest_name: str,
    email: str,
    reservation_id: str,
    room_type: str,
    check_in: str,
    check_out: str,
) -> None:
    try:
        _post({
            "sender": _sender(),
            "to": [{"email": email, "name": guest_name}],
            "subject": f"Reservation Confirmed — {reservation_id} | {config.HOTEL_NAME}",
            "htmlContent": _confirmed_html(guest_name, reservation_id, room_type, check_in, check_out),
        })
        if config.ADMIN_EMAIL:
            _post({
                "sender": _sender(),
                "to": [{"email": config.ADMIN_EMAIL}],
                "subject": f"New Reservation — {reservation_id}",
                "htmlContent": _admin_confirmed_html(guest_name, email, reservation_id, room_type, check_in, check_out),
            })
    except Exception:
        log.exception("Failed to send confirmation email for %s", reservation_id)


def notify_reservation_cancelled(
    guest_name: str,
    email: str,
    reservation_id: str,
    room_type: str,
    check_in: str,
    check_out: str,
) -> None:
    try:
        _post({
            "sender": _sender(),
            "to": [{"email": email, "name": guest_name}],
            "subject": f"Reservation Cancelled — {reservation_id} | {config.HOTEL_NAME}",
            "htmlContent": _cancelled_html(guest_name, reservation_id, room_type, check_in, check_out),
        })
        if config.ADMIN_EMAIL:
            _post({
                "sender": _sender(),
                "to": [{"email": config.ADMIN_EMAIL}],
                "subject": f"Reservation Cancelled — {reservation_id}",
                "htmlContent": _admin_cancelled_html(guest_name, email, reservation_id, room_type, check_in, check_out),
            })
    except Exception:
        log.exception("Failed to send cancellation email for %s", reservation_id)
