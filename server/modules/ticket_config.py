"""MODULE: event ticket configuration.

Events, ticket categories, prices, quantity limits, per-order limits, sales windows and availability status.
Nothing here is hard-coded per event: everything is data edited through the admin interface.
"""
import re
import unicodedata
from datetime import datetime

from ..db import utcnow
from ..security import HEX_RE, SLUG_RE, clean_text
from ..util import local_to_utc, parse_money


class ConfigError(ValueError):
    def __init__(self, errors):
        self.errors = errors if isinstance(errors, list) else [errors]
        super().__init__("; ".join(self.errors))


def derive_prefix(name: str) -> str:
    """First two letters of the event name (accents folded), e.g. 'Sample Night' -> 'SA'."""
    folded = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode()
    letters = re.sub(r"[^A-Za-z]", "", folded).upper()
    return letters[:2] if len(letters) >= 2 else ""


# ------------------------------------------------------------------ events
def validate_event(db, form, event_id=None):
    errs, d = [], {}

    def take(field, label, max_len, required=False):
        try:
            d[field] = clean_text(form.get(field), max_len, required, label)
        except ValueError as e:
            errs.append(str(e)); d[field] = ""

    take("name", "Event name", 120, True)
    take("slug", "URL slug", 80, True)
    take("description", "Description", 4000)
    take("info", "Essential ticket information", 600)
    take("venue", "Venue", 160, True)
    take("venue_address", "Venue address", 300)
    take("fee_label", "Fee label", 40)
    d["fee_label"] = d["fee_label"] or "Service fee"
    d["slug"] = d["slug"].lower()
    if d["slug"] and not SLUG_RE.match(d["slug"]):
        errs.append("URL slug may contain lowercase letters, digits and single hyphens only.")
    clash = db.one("SELECT id FROM events WHERE slug=? AND id IS NOT ?", (d["slug"], event_id))
    if clash:
        errs.append("That URL slug is already used by another event.")

    try:
        datetime.strptime(form.get("event_date", ""), "%Y-%m-%d"); d["event_date"] = form["event_date"]
    except ValueError:
        errs.append("Event date is required (YYYY-MM-DD)."); d["event_date"] = ""
    try:
        datetime.strptime(form.get("event_time", ""), "%H:%M"); d["event_time"] = form["event_time"]
    except ValueError:
        errs.append("Event time is required (HH:MM)."); d["event_time"] = ""

    cur = (form.get("currency") or "").strip().upper()
    if not re.fullmatch(r"[A-Z]{3}", cur):
        errs.append("Currency must be a 3-letter code, e.g. LKR."); cur = "LKR"
    d["currency"] = cur

    try:
        d["max_tickets_per_order"] = int(form.get("max_tickets_per_order", ""))
        if not 1 <= d["max_tickets_per_order"] <= 50:
            raise ValueError
    except ValueError:
        errs.append("Maximum tickets per order must be between 1 and 50."); d["max_tickets_per_order"] = 10

    try:
        pct = form.get("fee_percent", "0").strip() or "0"
        bp = round(float(pct) * 100)
        if not 0 <= bp <= 5000:
            raise ValueError
        d["fee_percent_bp"] = bp
    except ValueError:
        errs.append("Fee percentage must be between 0 and 50."); d["fee_percent_bp"] = 0
    try:
        d["fee_fixed_minor"] = parse_money(form.get("fee_fixed", "0") or "0")
    except ValueError as e:
        errs.append("Fixed fee: " + str(e)); d["fee_fixed_minor"] = 0

    for f, label in (("brand_primary", "Primary colour"), ("brand_accent", "Accent colour"), ("brand_bg", "Background colour")):
        v = (form.get(f) or "").strip()
        if not HEX_RE.match(v):
            errs.append(f"{label} must be a hex colour like #047A4A."); v = {"brand_primary": "#047A4A", "brand_accent": "#12A66A", "brand_bg": "#080A09"}[f]
        d[f] = v.upper()

    d["published"] = 1 if form.get("published") else 0
    d["ticketing_enabled"] = 1 if form.get("ticketing_enabled") else 0
    d["seo_noindex"] = 1 if form.get("seo_noindex") else 0
    d["featured"] = 1 if form.get("featured") else 0
    cid = (form.get("category_id") or "").strip()
    if cid and (not cid.isdigit() or not db.one("SELECT 1 FROM event_categories WHERE id=?", (int(cid),))):
        errs.append("Choose a valid category."); cid = ""
    d["category_id"] = int(cid) if cid else None

    # Ticket code: first two letters of the name unless an explicit 2-char code is given.
    explicit = re.sub(r"[^A-Za-z0-9]", "", form.get("ticket_prefix") or "").upper()
    prefix = explicit if explicit else derive_prefix(d["name"])
    if len(prefix) != 2:
        errs.append("Ticket code must be exactly 2 letters/digits (the event name has fewer than 2 Latin letters, please enter one).")
    d["ticket_prefix"] = prefix

    if event_id:
        issued = db.scalar("SELECT COUNT(*) FROM tickets WHERE event_id=?", (event_id,))
        old = db.one("SELECT ticket_prefix FROM events WHERE id=?", (event_id,))
        if issued and old and prefix != old["ticket_prefix"]:
            errs.append("The ticket code cannot change after tickets have been issued.")
            d["ticket_prefix"] = old["ticket_prefix"]

    # One (code, date) pair may belong to only one event, so ticket numbers stay globally unique.
    if d["event_date"] and len(d["ticket_prefix"]) == 2:
        yymmdd = d["event_date"][2:4] + d["event_date"][5:7] + d["event_date"][8:10]
        other = db.one("SELECT event_id FROM ticket_sequences WHERE prefix=? AND yymmdd=? AND event_id IS NOT ?",
                       (d["ticket_prefix"], yymmdd, event_id))
        other2 = db.one("SELECT id FROM events WHERE ticket_prefix=? AND event_date=? AND id IS NOT ?",
                        (d["ticket_prefix"], d["event_date"], event_id))
        if other or other2:
            errs.append(f"Another event already uses ticket code {d['ticket_prefix']} on this date. "
                        "Change the ticket code or the date so every ticket number stays unique.")
    return d, errs


def save_event(db, d, event_id=None):
    now = utcnow()
    cols = ["slug", "name", "ticket_prefix", "description", "info", "event_date", "event_time", "venue", "venue_address",
            "brand_primary", "brand_accent", "brand_bg", "currency", "published", "ticketing_enabled",
            "max_tickets_per_order", "fee_percent_bp", "fee_fixed_minor", "fee_label", "seo_noindex", "featured", "category_id"]
    vals = [d[c] for c in cols]
    if event_id:
        db.execute(f"UPDATE events SET {', '.join(c + '=?' for c in cols)}, updated_at=? WHERE id=?", (*vals, now, event_id))
        return event_id
    cur = db.execute(f"INSERT INTO events ({','.join(cols)}, created_at, updated_at) VALUES ({','.join('?' * len(cols))},?,?)",
                     (*vals, now, now))
    return cur.lastrowid


def get_event(db, event_id):
    return db.one("SELECT * FROM events WHERE id=?", (event_id,))


def get_event_by_slug(db, slug):
    return db.one("SELECT * FROM events WHERE slug=?", (slug,))


def public_events(db):
    return db.all("SELECT * FROM events WHERE published=1 ORDER BY event_date, event_time")


# ------------------------------------------------------------------ categories
def validate_category(db, event, form, category_id=None, tz="Asia/Colombo"):
    errs, d = [], {}
    try:
        d["name"] = clean_text(form.get("name"), 80, True, "Category name")
    except ValueError as e:
        errs.append(str(e)); d["name"] = ""
    try:
        d["description"] = clean_text(form.get("description"), 300, False, "Description")
    except ValueError as e:
        errs.append(str(e)); d["description"] = ""
    try:
        d["price_minor"] = parse_money(form.get("price", ""))
        if d["price_minor"] <= 0:
            raise ValueError("Price must be greater than zero.")
    except ValueError as e:
        errs.append("Price: " + str(e)); d["price_minor"] = 0
    for f, label, lo, hi in (("quantity_total", "Quantity", 0, 1_000_000), ("max_per_order", "Max per order", 1, 50)):
        try:
            d[f] = int(form.get(f, ""))
            if not lo <= d[f] <= hi:
                raise ValueError
        except ValueError:
            errs.append(f"{label} must be a whole number between {lo} and {hi}."); d[f] = lo
    if d["max_per_order"] > event["max_tickets_per_order"]:
        errs.append(f"Max per order cannot exceed the event limit ({event['max_tickets_per_order']}).")
    for f, label in (("sales_start", "Sales open"), ("sales_end", "Sales close")):
        try:
            d[f] = local_to_utc((form.get(f) or "").strip(), tz)
        except ValueError:
            errs.append(f"{label}: use the date picker."); d[f] = None
    if d["sales_start"] and d["sales_end"] and d["sales_end"] <= d["sales_start"]:
        errs.append("Sales must close after they open.")
    status = form.get("status", "active")
    if status not in ("active", "paused", "hidden"):
        errs.append("Invalid status."); status = "active"
    d["status"] = status
    d["require_attendee"] = 1 if form.get("require_attendee") else 0
    try:
        d["sort_order"] = int(form.get("sort_order") or 0)
    except ValueError:
        d["sort_order"] = 0
    dup = db.one("SELECT id FROM ticket_categories WHERE event_id=? AND name=? AND id IS NOT ?", (event["id"], d["name"], category_id))
    if dup:
        errs.append("This event already has a category with that name.")
    if category_id:                                           # cannot shrink below what is already sold/held
        taken = taken_count(db, category_id)
        if d["quantity_total"] < taken:
            errs.append(f"{taken} tickets are already sold or held; quantity cannot go below that.")
    return d, errs


def save_category(db, event_id, d, category_id=None):
    now = utcnow()
    cols = ["name", "description", "price_minor", "quantity_total", "max_per_order", "sales_start", "sales_end",
            "status", "require_attendee", "sort_order"]
    vals = [d[c] for c in cols]
    if category_id:
        db.execute(f"UPDATE ticket_categories SET {', '.join(c + '=?' for c in cols)}, updated_at=? WHERE id=?", (*vals, now, category_id))
        return category_id
    return db.execute(f"INSERT INTO ticket_categories (event_id,{','.join(cols)},created_at,updated_at) VALUES (?,{','.join('?' * len(cols))},?,?)",
                      (event_id, *vals, now, now)).lastrowid


# ------------------------------------------------------------------ availability
def taken_count(db, category_id, now=None):
    """Tickets sold (paid orders) plus tickets held by unexpired pending orders."""
    now = now or utcnow()
    return db.scalar(
        """SELECT COALESCE(SUM(oi.quantity),0) FROM order_items oi JOIN orders o ON o.id=oi.order_id
           WHERE oi.category_id=? AND (o.status='paid' OR (o.status='pending_payment' AND o.reserved_until > ?))""",
        (category_id, now))


def sold_count(db, category_id):
    return db.scalar("SELECT COALESCE(SUM(oi.quantity),0) FROM order_items oi JOIN orders o ON o.id=oi.order_id "
                     "WHERE oi.category_id=? AND o.status='paid'", (category_id,))


def category_state(db, cat, event, now=None):
    """Return a dict describing what a visitor may do with this category right now."""
    now = now or utcnow()
    taken = taken_count(db, cat["id"], now)
    remaining = max(0, cat["quantity_total"] - taken)
    if not event["published"] or not event["ticketing_enabled"] or cat["status"] == "paused":
        state = "paused"
    elif cat["sales_start"] and now < cat["sales_start"]:
        state = "upcoming"
    elif cat["sales_end"] and now >= cat["sales_end"]:
        state = "ended"
    elif remaining <= 0:
        state = "sold_out"
    else:
        state = "on_sale"
    return {"state": state, "remaining": remaining, "taken": taken,
            "max_selectable": min(cat["max_per_order"], event["max_tickets_per_order"], remaining) if state == "on_sale" else 0}


STATE_LABELS = {"on_sale": "On sale", "upcoming": "Sales not open yet", "ended": "Sales closed",
                "sold_out": "Sold out", "paused": "Sales paused"}


def visible_categories(db, event):
    rows = db.all("SELECT * FROM ticket_categories WHERE event_id=? AND status!='hidden' ORDER BY sort_order, price_minor, id", (event["id"],))
    now = utcnow()
    return [(r, category_state(db, r, event, now)) for r in rows]
