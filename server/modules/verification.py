"""MODULE: ticket verification & redemption (entry validation).

Scanning a QR (or typing a ticket number) looks the ticket up in the database. Redemption is a single atomic
UPDATE ... WHERE status='valid', so two gates scanning the same ticket at the same instant admit exactly one.
Every attempt - admitted or refused - leaves a row in ticket_scans.
"""
import re

from ..db import utcnow
from ..security import audit
from . import qrcodes

NUMBER_RE = re.compile(r"^EM-[A-Z0-9]{2}-\d{6}-\d{4,}$")


def find_ticket(db, cfg, presented: str):
    p = qrcodes.extract_token(presented)
    if NUMBER_RE.match(p.upper()):
        return db.one("SELECT * FROM tickets WHERE ticket_number=?", (p.upper(),))
    if qrcodes.token_well_formed(cfg.secret_key, p):
        return db.one("SELECT * FROM tickets WHERE qr_token=?", (p,))
    return None


def describe(db, t):
    ev = db.one("SELECT name, event_date, event_time, venue FROM events WHERE id=?", (t["event_id"],))
    return {"ticket_number": t["ticket_number"], "category": t["category_name"], "attendee": t["attendee_name"], "status": t["status"],
            "event": ev["name"], "event_id": t["event_id"], "redeemed_at": t["redeemed_at"]}


def _record(db, ticket, presented, result, user, gate):
    db.execute("INSERT INTO ticket_scans (ticket_id,presented,result,user_id,gate,created_at) VALUES (?,?,?,?,?,?)",
               (ticket["id"] if ticket else None, ticket["ticket_number"] if ticket else presented[:80],
                result, user["id"] if user else None, gate, utcnow()))


def check(db, cfg, presented: str, user=None, gate=None):
    """Look up without admitting."""
    t = find_ticket(db, cfg, presented)
    if not t:
        return {"result": "invalid", "message": "Not a valid Event Ministry ticket."}
    return {"result": {"valid": "valid", "redeemed": "already_used", "void": "void"}[t["status"]], "ticket": describe(db, t)}


def redeem(db, cfg, presented: str, user, gate=None, event_id=None):
    with db.tx():
        t = find_ticket(db, cfg, presented)
        if not t:
            _record(db, None, presented, "invalid", user, gate)
            return {"result": "invalid", "message": "Not a valid Event Ministry ticket."}
        if event_id and t["event_id"] != event_id:
            _record(db, t, presented, "wrong_event", user, gate)
            return {"result": "wrong_event", "message": "This ticket is for a different event.", "ticket": describe(db, t)}
        cur = db.execute("UPDATE tickets SET status='redeemed', redeemed_at=?, redeemed_by=? WHERE id=? AND status='valid'",
                         (utcnow(), user["id"], t["id"]))
        t = db.one("SELECT * FROM tickets WHERE id=?", (t["id"],))
        if cur.rowcount == 1:
            _record(db, t, presented, "admitted", user, gate)
            audit("ticket.redeemed", "ticket", t["ticket_number"], {"gate": gate}, db=db, user=user)
            return {"result": "admitted", "message": "Valid - admit one.", "ticket": describe(db, t)}
        res = "already_used" if t["status"] == "redeemed" else "void"
        _record(db, t, presented, res, user, gate)
        audit("ticket.scan_refused", "ticket", t["ticket_number"], {"reason": res, "gate": gate}, db=db, user=user)
        msg = "ALREADY USED - do not admit." if res == "already_used" else "Ticket cancelled/refunded - do not admit."
        return {"result": res, "message": msg, "ticket": describe(db, t)}
