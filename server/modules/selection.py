"""MODULE: ticket selection & pricing.

The browser only *suggests* a basket. `build_quote` re-reads prices, limits, windows and availability
from the database every time, and is the only place totals are computed.
"""
from dataclasses import dataclass, field

from ..util import fmt_money
from .ticket_config import category_state


class SelectionError(ValueError):
    def __init__(self, errors):
        self.errors = errors if isinstance(errors, list) else [errors]
        super().__init__("; ".join(self.errors))


@dataclass
class Line:
    category_id: int
    name: str
    unit_price_minor: int
    quantity: int
    line_total_minor: int
    require_attendee: bool


@dataclass
class Quote:
    event_id: int
    currency: str
    lines: list = field(default_factory=list)
    subtotal_minor: int = 0
    fee_minor: int = 0
    fee_label: str = "Service fee"
    total_minor: int = 0
    ticket_count: int = 0

    def money(self, minor):
        return fmt_money(minor, self.currency)


def compute_fee(event, subtotal_minor: int) -> int:
    if subtotal_minor <= 0:
        return 0
    pct = (subtotal_minor * event["fee_percent_bp"] + 5000) // 10000        # round half up
    return pct + event["fee_fixed_minor"]


def parse_selection(form) -> dict:
    """Form fields named qty_<category_id> -> {category_id: qty}. Non-numeric input is rejected."""
    sel = {}
    for key, val in form.items():
        if key.startswith("qty_"):
            try:
                cid = int(key[4:]); qty = int(val or 0)
            except ValueError:
                raise SelectionError("Invalid ticket quantity.")
            if qty < 0 or qty > 100:
                raise SelectionError("Invalid ticket quantity.")
            if qty:
                sel[cid] = qty
    return sel


def build_quote(db, event, selection: dict) -> Quote:
    if not event["published"] or not event["ticketing_enabled"]:
        raise SelectionError("Tickets for this event are not on sale.")
    if not selection:
        raise SelectionError("Choose at least one ticket.")
    q = Quote(event_id=event["id"], currency=event["currency"], fee_label=event["fee_label"])
    errors = []
    for cid, qty in sorted(selection.items()):
        cat = db.one("SELECT * FROM ticket_categories WHERE id=? AND event_id=? AND status!='hidden'", (cid, event["id"]))
        if not cat:
            errors.append("One of the selected ticket categories is no longer available."); continue
        st = category_state(db, cat, event)
        if st["state"] != "on_sale":
            msgs = {"sold_out": "is sold out", "upcoming": "is not on sale yet", "ended": "is no longer on sale", "paused": "is not available right now"}
            errors.append(f"{cat['name']} {msgs[st['state']]}."); continue
        if qty > cat["max_per_order"]:
            errors.append(f"You can buy at most {cat['max_per_order']} {cat['name']} tickets per order.")
        elif qty > st["remaining"]:
            errors.append(f"Only {st['remaining']} {cat['name']} ticket(s) left.")
        q.lines.append(Line(cat["id"], cat["name"], cat["price_minor"], qty, cat["price_minor"] * qty, bool(cat["require_attendee"])))
        q.ticket_count += qty
    if q.ticket_count > event["max_tickets_per_order"]:
        errors.append(f"You can buy at most {event['max_tickets_per_order']} tickets per order.")
    if errors:
        raise SelectionError(errors)
    q.subtotal_minor = sum(l.line_total_minor for l in q.lines)
    q.fee_minor = compute_fee(event, q.subtotal_minor)
    q.total_minor = q.subtotal_minor + q.fee_minor
    return q
