"""Public ticket purchase flow, order access and ticket check. Thin: all rules live in server/modules/."""
import io
import secrets
from pathlib import Path

from markupsafe import Markup
import re
from datetime import date
from ..db import utcnow
from flask import (Blueprint, Response, abort, flash, g, jsonify, redirect, render_template, request, send_file,
                   send_from_directory, session, url_for)

from .. import delivery, postprocess, seo
from ..util import amount_str, nice_date
from ..modules import settings as site_settings
from ..modules import orders as orders_mod, payment_service, pdfgen, verification, qrcodes
from ..modules.selection import SelectionError, build_quote, parse_selection
from ..modules.ticket_config import STATE_LABELS, get_event_by_slug, public_events, visible_categories, category_state
from ..modules.orders import OrderError
from ..modules.payment_service import PaymentError
from ..security import audit, clean_text, rate_limit, valid_email, PHONE_RE

bp = Blueprint("public", __name__)


# ------------------------------------------------------------------ events & selection
@bp.get("/tickets")
def event_list():
    items = []
    for e in public_events(g.db):
        cats = visible_categories(g.db, e)
        states = [s["state"] for _, s in cats]
        status = ("on_sale" if "on_sale" in states else "sold_out" if states and all(s == "sold_out" for s in states)
                  else "upcoming" if "upcoming" in states else "closed")
        prices = [c["price_minor"] for c, s in cats if s["state"] == "on_sale"] or [c["price_minor"] for c, _ in cats]
        items.append({"event": e, "status": status, "from_price": min(prices) if prices else None})
    indexable = [i["event"] for i in items if seo.event_indexable(i["event"])]
    ld = [seo.breadcrumbs(g.cfg, [("Home", "/"), ("Tickets", "/tickets")])]
    if indexable:
        ld.append({"@context": "https://schema.org", "@type": "ItemList", "itemListElement": [
            {"@type": "ListItem", "position": n + 1, "url": seo.abs_url(g.cfg, f"/tickets/{e['slug']}")} for n, e in enumerate(indexable)]})
    head = seo.head_tags(g.cfg, title="Event Tickets — Event Ministry",
                         description="Browse events on Event Ministry, choose your tickets and pay securely online. Every ticket is a personal QR code you can show on your phone or print.",
                         path="/tickets", jsonld=ld, db=g.db, s=site_settings.load(g.db))
    return render_template("public/events.html", items=items, STATE_LABELS=STATE_LABELS, seo_head=head)


def _event_or_404(slug):
    e = get_event_by_slug(g.db, slug)
    if not e or not e["published"]:
        abort(404)
    return e


@bp.get("/events/<slug>")
def event_detail(slug):
    from ..modules import media as media_mod
    e = _event_or_404(slug)
    row = g.db.one("SELECT * FROM event_portfolio WHERE event_id=?", (e["id"],))
    d = dict(row) if row else {}
    lines = lambda k: [x.strip() for x in (d.get(k) or "").splitlines() if x.strip()]

    def pairs(k, sep):
        return [tuple(p.strip() for p in (x.split(sep, 1) + [""])[:2]) for x in lines(k)]
    media = g.db.all("SELECT m.* FROM event_gallery g JOIN media m ON m.id=g.media_id WHERE g.event_id=? ORDER BY g.sort_order, g.id", (e["id"],))
    head = seo.head_tags(g.cfg, title=f"{e['name']} — Event Ministry", description=seo.event_description(e, nice_date), path=f"/events/{slug}",
                         db=g.db, s=site_settings.load(g.db), robots="index,follow" if seo.event_indexable(e) else "noindex,follow")
    return render_template(
        "public/event_detail.html", event=e, seo_head=head, past=seo.event_is_past(g.cfg, e), overview=d.get("overview") or e["description"],
        highlights=lines("highlights"), stats=pairs("stats", ":") if d.get("stats_verified") else [],
        sponsors=pairs("sponsors", "|"), coverage=[(t, u) for t, u in pairs("coverage", "|") if u.startswith("https://")],
        photos=[media_mod.picture(g.cfg, m, sizes="(max-width: 600px) 92vw, 360px", alt=m["alt"] or e["name"]) for m in media if m["kind"] == "image"],
        videos=[media_mod.picture(g.cfg, m) for m in media if m["kind"] != "image"])


@bp.get("/tickets/<slug>")
def event_tickets(slug):
    return render_event_page(_event_or_404(slug))


def render_event_page(e, preview=False):
    """The public event page. `preview=True` is used by the admin to see an unpublished event exactly as visitors will."""
    from ..modules import media as media_mod
    slug = e["slug"]
    cats = visible_categories(g.db, e)
    title = f"{e['name']} Tickets — {nice_date(e['event_date'])} | Event Ministry"
    if len(title) > 70:                                   # keep search-result titles from being cut off: drop the date, then shorten the name
        title = f"{e['name']} Tickets | Event Ministry"
        if len(title) > 70:
            title = f"{e['name'][:70 - len(' Tickets | Event Ministry') - 1].rstrip()}… Tickets | Event Ministry"
    desc = seo.event_description(e, nice_date)
    indexable = seo.event_indexable(e) and not preview
    ld = []
    images = seo.event_images(g.cfg, g.db, e)
    if indexable:
        ev_ld = seo.event_jsonld(g.cfg, e, cats, amount_str, images)
        ld = ([ev_ld] if ev_ld else []) + [seo.breadcrumbs(g.cfg, [("Home", "/"), ("Tickets", "/tickets"), (e["name"], f"/tickets/{slug}")])]
    head = seo.head_tags(g.cfg, title=title, description=desc, path=f"/tickets/{slug}", image=images[0] if images else None, db=g.db,
                         s=site_settings.load(g.db), image_alt=f"{e['name']} poster",
                         robots="index,follow,max-image-preview:large" if indexable else "noindex,follow", jsonld=ld)
    cover = media_mod.get(g.db, e["cover_media_id"])
    cover_html = media_mod.picture(g.cfg, cover, sizes="(max-width: 860px) 92vw, 520px", cls="tk-cover", alt=cover["alt"] or e["name"], eager=True) if cover and cover["kind"] == "image" else ""
    gallery = [media_mod.picture(g.cfg, m, sizes="(max-width: 600px) 46vw, 220px", cls="tk-gal", alt=m["alt"] or e["name"]) if m["kind"] == "image"
               else media_mod.picture(g.cfg, m, cls="tk-gal") for m in g.db.all(
                   "SELECT m.* FROM event_gallery g JOIN media m ON m.id=g.media_id WHERE g.event_id=? ORDER BY g.sort_order, g.id", (e["id"],))]
    category = g.db.scalar("SELECT name FROM event_categories WHERE id=?", (e["category_id"],)) if e["category_id"] else None
    return render_template("public/select.html", event=e, cats=cats, STATE_LABELS=STATE_LABELS, errors=[], preset=session.get("cart", {}).get(slug, {}),
                           seo_head=head, page_title=title, cover_html=cover_html, gallery=gallery, category=category, preview=preview,
                           past=seo.event_is_past(g.cfg, e))


@bp.post("/tickets/<slug>/select")
@rate_limit("select", 40, 60)
def select(slug):
    e = _event_or_404(slug)
    try:
        sel = parse_selection(request.form)
        build_quote(g.db, e, sel)
    except SelectionError as err:
        return render_template("public/select.html", event=e, cats=visible_categories(g.db, e), STATE_LABELS=STATE_LABELS,
                               errors=err.errors, preset=dict(request.form)), 422
    cart = session.get("cart", {})
    cart[slug] = {str(k): v for k, v in sel.items()}
    session["cart"] = cart
    return redirect(url_for("public.checkout", slug=slug))


# ------------------------------------------------------------------ checkout
def _cart_selection(slug):
    return {int(k): v for k, v in session.get("cart", {}).get(slug, {}).items()}


def _idem(slug):
    k = session.setdefault("idem", {})
    if slug not in k:
        k[slug] = secrets.token_urlsafe(24)
        session["idem"] = k
    return k[slug]


def _render_checkout(e, quote, errors=None, form=None, status=200):
    return render_template("public/checkout.html", event=e, quote=quote, errors=errors or [], form=form or {}, idem=_idem(e["slug"])), status


@bp.get("/tickets/<slug>/checkout")
def checkout(slug):
    e = _event_or_404(slug)
    try:
        quote = build_quote(g.db, e, _cart_selection(slug))
    except SelectionError as err:
        for m in err.errors:
            flash(m)
        return redirect(url_for("public.event_tickets", slug=slug))
    form = {}
    if g.customer:                                                      # signed-in visitors: details pre-filled, still editable
        c = g.customer
        form = {"buyer_name": c["name"], "buyer_email": c["email"], "buyer_email2": c["email"], "buyer_phone": c["phone"]}
    return _render_checkout(e, quote, form=form)


def _collect_buyer_and_attendees(quote, form):
    errors, buyer = [], {}
    try:
        buyer["name"] = clean_text(form.get("buyer_name"), 100, True, "Your name")
    except ValueError as x:
        errors.append(str(x)); buyer["name"] = ""
    buyer["email"] = (form.get("buyer_email") or "").strip().lower()
    if not valid_email(buyer["email"]):
        errors.append("Enter a valid email address.")
    buyer["phone"] = (form.get("buyer_phone") or "").strip()
    if not PHONE_RE.match(buyer["phone"]):
        errors.append("Enter a valid phone number.")
    if form.get("buyer_email") != form.get("buyer_email2"):
        errors.append("The two email addresses do not match.")
    att = {}
    for ln in quote.lines:
        people = []
        for i in range(ln.quantity):
            name = (form.get(f"att_{ln.category_id}_{i}_name") or "").strip()
            email = (form.get(f"att_{ln.category_id}_{i}_email") or "").strip().lower()
            if ln.require_attendee:
                try:
                    name = clean_text(name, 100, True, f"Attendee name for {ln.name} ticket {i + 1}")
                except ValueError as x:
                    errors.append(str(x))
            else:
                name = clean_text(name, 100) or buyer.get("name", "")
            if email and not valid_email(email):
                errors.append(f"Attendee email for {ln.name} ticket {i + 1} is not valid.")
            people.append((name, email or None))
        att[ln.category_id] = people
    if not form.get("confirm"):
        errors.append("Please confirm the order details to continue.")
    if not form.get("consent"):
        errors.append("Please agree to the terms of sale, refund policy and privacy notice to continue.")
    else:
        buyer["consent"] = True                                        # recorded with the order: when and which wording version
    return buyer, att, errors


@bp.post("/tickets/<slug>/checkout")
@rate_limit("checkout", 12, 60)
def checkout_post(slug):
    e = _event_or_404(slug)
    try:
        quote = build_quote(g.db, e, _cart_selection(slug))          # prices + availability re-validated on the server
    except SelectionError as err:
        for m in err.errors:
            flash(m)
        return redirect(url_for("public.event_tickets", slug=slug))
    if not payment_service.active_gateway(g.cfg):
        return _render_checkout(e, quote, ["Online payment is not switched on yet, so we cannot take an order. Please check back soon."], request.form, 503)
    buyer, att, errors = _collect_buyer_and_attendees(quote, request.form)
    if errors:
        return _render_checkout(e, quote, errors, request.form, 422)
    idem = _idem(slug)
    if g.customer:
        buyer["customer_id"] = g.customer["id"]
        if not g.customer["phone"]:
            g.db.execute("UPDATE customers SET phone=? WHERE id=?", (buyer["phone"], g.customer["id"]))   # remember it for next time
    try:
        order, created = orders_mod.create_order(g.db, g.cfg, e, quote, buyer, att, idem, request.remote_addr)
    except OrderError as err:
        return _render_checkout(e, quote, [str(err)], request.form, 409)
    _grant(order)
    session.get("idem", {}).pop(slug, None); session.modified = True
    session.get("cart", {}).pop(slug, None); session.modified = True
    if order["status"] == "paid":
        return redirect(url_for("public.order_page", public_id=order["public_id"]))
    return _begin_payment(order, e)


def _begin_payment(order, event):
    try:
        result = payment_service.start_payment(g.db, g.cfg, order, event)
    except PaymentError as err:
        flash(str(err))
        return redirect(url_for("public.order_page", public_id=order["public_id"]))
    if result.kind == "redirect":
        return redirect(result.url, 303)
    return render_template("public/pay_redirect.html", result=result, order=order)


# ------------------------------------------------------------------ order access
def _grant(order):
    s = session.get("orders", [])
    if order["public_id"] not in s:
        s.append(order["public_id"])
    session["orders"] = s[-20:]


def _authorised_order(public_id):
    order = orders_mod.get_by_public_id(g.db, public_id)
    if not order:
        abort(404)
    tok = request.args.get("t", "")
    if tok and secrets.compare_digest(tok.encode(), order["access_token"].encode()):
        _grant(order)
        return order
    if public_id in session.get("orders", []):
        return order
    if g.get("customer") and order["customer_id"] == g.customer["id"]:      # signed-in owner
        return order
    abort(404)                                                       # do not reveal whether the order exists


@bp.get("/orders/lookup")
def lookup_form():
    return render_template("public/lookup.html", error=None)


@bp.post("/orders/lookup")
@rate_limit("lookup", 8, 600)
def lookup_post():
    order = orders_mod.lookup(g.db, request.form.get("order_id", ""), request.form.get("email", ""))
    if not order:
        return render_template("public/lookup.html", error="We could not find an order with those details."), 404
    _grant(order)
    return redirect(url_for("public.order_page", public_id=order["public_id"]))


@bp.get("/orders/<public_id>")
@rate_limit("order-view", 60, 60)
def order_page(public_id):
    order = _authorised_order(public_id)
    orders_mod.expire_stale(g.db)
    order = orders_mod.get_by_public_id(g.db, public_id)
    if request.args.get("from") == "gateway" and order["status"] in ("pending_payment", "failed", "cancelled", "expired"):
        oid = payment_service.reconcile_order(g.db, g.cfg, order)          # server-side verification where the gateway supports it
        if oid:
            postprocess.spawn(g.cfg, oid)
        order = orders_mod.get_by_public_id(g.db, public_id)
    event = g.db.one("SELECT * FROM events WHERE id=?", (order["event_id"],))
    tickets = orders_mod.order_tickets(g.db, order["id"])
    if order["status"] == "paid" and any(not t["pdf_path"] for t in tickets):
        pdfgen.ensure_order_pdfs(g.db, g.cfg, order["id"])
        tickets = orders_mod.order_tickets(g.db, order["id"])
    return render_template("public/order.html", order=order, event=event, items=orders_mod.order_items(g.db, order["id"]), tickets=tickets,
                           token=order["access_token"], cancelled=request.args.get("from") == "cancel")


@bp.get("/orders/<public_id>/status.json")
@rate_limit("order-poll", 60, 60)
def order_status(public_id):
    order = _authorised_order(public_id)
    return jsonify(status=order["status"])


@bp.post("/orders/<public_id>/pay")
@rate_limit("order-pay", 10, 60)
def order_pay(public_id):
    order = _authorised_order(public_id)
    event = g.db.one("SELECT * FROM events WHERE id=?", (order["event_id"],))
    return _begin_payment(order, event)


@bp.get("/orders/<public_id>/tickets/<number>.pdf")
@rate_limit("download", 60, 60)
def ticket_pdf(public_id, number):
    order = _authorised_order(public_id)
    t = g.db.one("SELECT * FROM tickets WHERE order_id=? AND ticket_number=?", (order["id"], number))
    if not t or t["status"] == "void":
        abort(404)
    p = pdfgen.ensure_pdf(g.db, g.cfg, t)
    return send_file(p, mimetype="application/pdf", as_attachment=True, download_name=f"{t['ticket_number']}.pdf")


@bp.get("/orders/<public_id>/qr/<number>")
@rate_limit("download", 60, 60)
def ticket_view(public_id, number):
    """Phone-friendly ticket: large QR on screen for the gate, plus the PDF download. Same access rules as the PDF."""
    order = _authorised_order(public_id)
    t = g.db.one("SELECT * FROM tickets WHERE order_id=? AND ticket_number=?", (order["id"], number))
    if not t or t["status"] == "void":
        abort(404)
    event = g.db.one("SELECT * FROM events WHERE id=?", (t["event_id"],))
    tickets = orders_mod.order_tickets(g.db, order["id"])
    idx = [x["ticket_number"] for x in tickets].index(number)
    qr_svg = Markup(qrcodes.svg(qrcodes.token_url(g.cfg.base_url, t["qr_token"])))
    return render_template("public/ticket_view.html", t=t, order=order, event=event, qr_svg=qr_svg, token=order["access_token"],
                           prev_t=tickets[idx - 1]["ticket_number"] if idx > 0 else None,
                           next_t=tickets[idx + 1]["ticket_number"] if idx < len(tickets) - 1 else None, pos=idx + 1, total=len(tickets))


@bp.get("/orders/<public_id>/tickets.zip")
@rate_limit("download", 60, 60)
def tickets_zip(public_id):
    order = _authorised_order(public_id)
    if order["status"] != "paid":
        abort(404)
    data = pdfgen.order_zip(g.db, g.cfg, order)
    return send_file(io.BytesIO(data), mimetype="application/zip", as_attachment=True, download_name=f"tickets-{order['public_id']}.zip")


# ------------------------------------------------------------------ QR landing + media
@bp.get("/v/<token>")
@rate_limit("verify", 60, 60)
def ticket_landing(token):
    """What a phone camera shows when it scans a ticket. Shows validity only - no personal data. Entry is
    granted by staff in the admin scanner, never by this public page."""
    res = verification.check(g.db, g.cfg, token)
    return render_template("public/ticket_check.html", res=res)


@bp.get("/media/posters/<name>")
def poster(name):
    safe = Path(name).name
    return send_from_directory(Path(g.cfg.storage_dir) / "posters", safe, max_age=3600)


@bp.get("/media/library/<name>")
def library_media(name):
    """Public files from the media library (images, videos). Names are random; Range requests work for video."""
    from ..modules import media as media_mod
    safe = Path(name).name
    return send_from_directory(media_mod.folder(g.cfg), safe, max_age=3600, conditional=True)


# ------------------------------------------------------------------ legal pages (drafts: see modules/legal.py)
def _legal(key):
    from ..modules import legal, settings as site_settings
    title, sections = legal.page(key, g.cfg, site_settings.load(g.db))
    return render_template("public/legal.html", title=title, sections=sections, version=legal.LEGAL_VERSION, pages=legal.PAGES, key=key)


for _k, (_t, _p) in __import__("server.modules.legal", fromlist=["PAGES"]).PAGES.items():
    bp.add_url_rule(_p, f"legal_{_k.replace('-', '_')}", (lambda k=_k: _legal(k)), methods=["GET"])


INQUIRY_TYPES = {"general": "General Inquiries", "organize": "Event Organization Inquiries", "corporate": "Corporate Partnerships",
                 "sponsor": "Sponsorship Opportunities", "media": "Media and Collaborations", "ticketing": "Ticketing Support",
                 "custom": "Custom Event Request"}
# name, label, input type, max length, required
INQUIRY_FIELDS = [("name", "Full name", "text", 100, True), ("email", "Email address", "email", 200, True), ("phone", "Contact number", "tel", 30, True),
                  ("kind", "Inquiry type", "select", 20, True), ("event_type", "Event type", "text", 100, False),
                  ("audience", "Estimated audience", "number", 7, False), ("preferred_date", "Preferred date", "date", 10, False),
                  ("venue", "Venue", "text", 150, False), ("budget", "Estimated budget (optional)", "text", 60, False),
                  ("message", "Message", "textarea", 3000, True)]


@bp.route("/inquiry", methods=["GET", "POST"])
@rate_limit("inquiry", 20, 600)
def inquiry():
    values, errors = {"kind": request.args.get("type", "general")}, {}
    if request.method == "POST":
        if request.form.get("website"):                      # honeypot: bots fill it, people never see it
            return redirect("/inquiry?sent=1", 303)
        for k, label, kind, mx, req in INQUIRY_FIELDS:
            v = values[k] = re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", "", (request.form.get(k) or "").replace("\r\n", "\n")).strip()
            if req and not v:
                errors[k] = f"{label} is required."
            elif len(v) > mx:
                errors[k] = f"{label} must be at most {mx} characters."
        if values["email"] and not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", values["email"]):
            errors["email"] = "Enter a valid email address."
        if values["phone"] and not re.fullmatch(r"\+?[\d\s()-]{7,30}", values["phone"]):
            errors["phone"] = "Enter a valid contact number."
        if values["kind"] not in INQUIRY_TYPES:
            errors["kind"] = "Choose an inquiry type."
        if values["audience"] and not re.fullmatch(r"[1-9]\d{0,6}", values["audience"]):
            errors["audience"] = "Enter a whole number above zero."
        if values["preferred_date"]:
            try:
                if date.fromisoformat(values["preferred_date"]) < date.today():
                    errors["preferred_date"] = "Choose today or a later date."
            except ValueError:
                errors["preferred_date"] = "Enter a valid date."
        if not errors:
            keys = [f[0] for f in INQUIRY_FIELDS]
            g.db.execute(f"INSERT INTO inquiries (created_at,{','.join(keys)}) VALUES (?{',?' * len(keys)})", (utcnow(), *[values[k] for k in keys]))
            return redirect("/inquiry?sent=1", 303)
    return render_template("public/inquiry.html", fields=INQUIRY_FIELDS, types=INQUIRY_TYPES, values=values, errors=errors,
                           sent=request.args.get("sent") == "1"), 422 if errors else 200
