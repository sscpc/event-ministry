"""MODULE: website content management.

Editable copy lives in index.html between markers  <!--cms:key-->default text<!--/cms-->  so the defaults are always the text
that is actually in the page (no second copy to drift). Admin edits are stored in site_content as a *draft*; the public site
shows the *published* value; "Preview" renders drafts; "Publish" promotes them. Text is escaped on output - no HTML injection.
Dynamic blocks (announcement bar, promotions, social links, contact details, real event cards, featured events) are rendered
from the database into the slots marked  <!--cms-slot:name-->.
"""
import re
from datetime import datetime, timezone
from html import escape, unescape

from ..db import utcnow
from ..security import audit
from . import media as media_mod
from ..util import fmt_money
from .ticket_config import STATE_LABELS, public_events, visible_categories

MARK_RE = re.compile(r"<!--cms:([\w.]+)-->(.*?)<!--/cms-->", re.S)

# key -> (label, page group, max length, multiline)
META = {
    "hero.eyebrow": ("Small heading above the title", "home", 80, False), "hero.title_a": ("Title, line 1", "home", 60, False),
    "hero.title_b": ("Title, line 2 (white part)", "home", 40, False), "hero.title_c": ("Title, line 2 (green part)", "home", 40, False),
    "hero.lead": ("Intro paragraph", "home", 300, True), "hero.cta_primary": ("Main button text", "home", 30, False),
    "home.intro_eyebrow": ("Intro section: small heading", "home", 60, False), "home.intro_title": ("Intro section: title", "home", 120, False),
    "home.intro_lead": ("Intro section: paragraph", "home", 300, True), "home.events_eyebrow": ("Events section: small heading", "home", 60, False),
    "home.events_title": ("Events section: title", "home", 120, False), "home.steps_eyebrow": ("Steps section: small heading", "home", 60, False),
    "home.steps_title": ("Steps section: title", "home", 120, False), "home.cta_eyebrow": ("Closing section: small heading", "home", 60, False),
    "home.cta_title": ("Closing section: title", "home", 120, False), "home.cta_text": ("Closing section: paragraph", "home", 300, True),
    "hero.cta_secondary": ("Second button text", "home", 30, False), "hero.foot": ("Tagline under the buttons", "home", 80, False),
    "about.eyebrow": ("Small heading", "about", 60, False), "about.title": ("Main heading", "about", 160, True),
    "about.lead": ("Introduction", "about", 400, True), "vision.text": ("Vision statement", "about", 300, True),
    "mission.text": ("Mission statement", "about", 300, True),
    "events.title": ("Page heading", "events", 100, False), "events.lead": ("Page introduction", "events", 300, True),
    "featured.title": ("Featured section heading", "events", 100, False),
    "services.title": ("Page heading (new line = line break)", "services", 120, True), "services.lead": ("Page introduction", "services", 300, True),
    "contact.title": ("Page heading", "contact", 100, False), "contact.lead": ("Introduction", "contact", 300, True),
    "footer.desc": ("Footer description", "footer", 200, True), "footer.copy": ("Footer copyright line (after the year)", "footer", 120, False),
}
META.update({'about.story': ('Our Story text', 'about', 600, True), 'about.who': ('Who We Are text', 'about', 600, True), 'value.creativity': ('Creativity description', 'about', 600, True), 'value.professionalism': ('Professionalism description', 'about', 600, True), 'value.innovation': ('Innovation description', 'about', 600, True), 'value.collaboration': ('Collaboration description', 'about', 600, True), 'value.excellence': ('Excellence description', 'about', 600, True), 'value.reliability': ('Reliability description', 'about', 600, True), 'about.philosophy': ('Philosophy text', 'about', 600, True), 'about.future': ('Future Direction text', 'about', 600, True), 'about.cta': ('Contact CTA text', 'about', 600, True), 'svc1.title': ('Event Planning: title', 'services', 600, True), 'svc1.intro': ('Event Planning: short introduction', 'services', 600, True), 'svc1.desc': ('Event Planning: description', 'services', 600, True), 'svc1.items': ('Event Planning: deliverables, one per line', 'services', 600, True), 'svc2.title': ('Event Management: title', 'services', 600, True), 'svc2.intro': ('Event Management: short introduction', 'services', 600, True), 'svc2.desc': ('Event Management: description', 'services', 600, True), 'svc2.items': ('Event Management: deliverables, one per line', 'services', 600, True), 'svc3.title': ('Event Production: title', 'services', 600, True), 'svc3.intro': ('Event Production: short introduction', 'services', 600, True), 'svc3.desc': ('Event Production: description', 'services', 600, True), 'svc3.items': ('Event Production: deliverables, one per line', 'services', 600, True), 'svc4.title': ('Corporate Events: title', 'services', 600, True), 'svc4.intro': ('Corporate Events: short introduction', 'services', 600, True), 'svc4.desc': ('Corporate Events: description', 'services', 600, True), 'svc4.items': ('Corporate Events: deliverables, one per line', 'services', 600, True), 'svc5.title': ('Entertainment and Live Experiences: title', 'services', 600, True), 'svc5.intro': ('Entertainment and Live Experiences: short introduction', 'services', 600, True), 'svc5.desc': ('Entertainment and Live Experiences: description', 'services', 600, True), 'svc5.items': ('Entertainment and Live Experiences: deliverables, one per line', 'services', 600, True), 'svc6.title': ('Creative Direction and Event Branding: title', 'services', 600, True), 'svc6.intro': ('Creative Direction and Event Branding: short introduction', 'services', 600, True), 'svc6.desc': ('Creative Direction and Event Branding: description', 'services', 600, True), 'svc6.items': ('Creative Direction and Event Branding: deliverables, one per line', 'services', 600, True), 'svc7.title': ('Digital Ticketing and Registration: title', 'services', 600, True), 'svc7.intro': ('Digital Ticketing and Registration: short introduction', 'services', 600, True), 'svc7.desc': ('Digital Ticketing and Registration: description', 'services', 600, True), 'svc7.items': ('Digital Ticketing and Registration: deliverables, one per line', 'services', 600, True), 'svc8.title': ('Event Marketing and Promotion: title', 'services', 600, True), 'svc8.intro': ('Event Marketing and Promotion: short introduction', 'services', 600, True), 'svc8.desc': ('Event Marketing and Promotion: description', 'services', 600, True), 'svc8.items': ('Event Marketing and Promotion: deliverables, one per line', 'services', 600, True)})
META.update({'process.1': ('Process step 1', 'services', 800, True), 'process.2': ('Process step 2', 'services', 800, True), 'process.3': ('Process step 3', 'services', 800, True), 'process.4': ('Process step 4', 'services', 800, True), 'process.5': ('Process step 5', 'services', 800, True), 'process.6': ('Process step 6', 'services', 800, True), 'partners.list': ('Verified partners, one per line', 'services', 800, True), 'join.text': ('Join Our Team text', 'about', 800, True), 'faq.1': ('FAQ answer: Can you organize my event?', 'contact', 800, True), 'faq.2': ('FAQ answer: How do I book tickets?', 'contact', 800, True), 'faq.3': ('FAQ answer: How are payments handled?', 'contact', 800, True), 'faq.4': ('FAQ answer: Where are my tickets?', 'contact', 800, True), 'faq.5': ('FAQ answer: Can I get a refund?', 'contact', 800, True)})
META.update({'faq.q1': ('FAQ question 1', 'contact', 200, False), 'faq.q2': ('FAQ question 2', 'contact', 200, False), 'faq.q3': ('FAQ question 3', 'contact', 200, False), 'faq.q4': ('FAQ question 4', 'contact', 200, False), 'faq.q5': ('FAQ question 5', 'contact', 200, False)})
GROUPS = [("home", "Homepage"), ("about", "About Us"), ("events", "Our Events"), ("services", "What We Do"), ("contact", "Contact Us"), ("footer", "Footer")]
VIEW_OF_GROUP = {g: g for g in ("home", "about", "events", "services", "contact")}
IMAGE_SLOTS = [("about", "About Us photo", "about")]
IMAGE_SLOTS += [(f"partner-{n}", f"Partner logo {n} (set the media alt text to the partner name)", "services") for n in range(1, 9)]
IMAGE_SLOTS += [(f"svc-{n}", f"Service {n} photo", "services") for n in range(1, 9)]


def _plain(inner):
    return unescape(re.sub(r"<br\s*/?>", "\n", inner))


def fields(html):
    """Editable text fields found in the page: [{key, default, label, group, max, multiline}]"""
    out = []
    for key, inner in MARK_RE.findall(html):
        label, group, mx, ml = META.get(key, (key, "home", 300, False))
        out.append({"key": key, "default": _plain(inner), "label": label, "group": group, "max": mx, "multiline": ml})
    return out


def _rows(db):
    return {r["key"]: r for r in db.all("SELECT * FROM site_content")}


def values(db, draft=False):
    """key -> text to show. Preview (draft=True) prefers the draft; the public site only ever sees published values."""
    out = {}
    for k, r in _rows(db).items():
        v = (r["draft"] if (draft and r["draft"] is not None) else r["published"])
        if v is not None:
            out[k] = v
    return out


def pending_count(db):
    return db.scalar("SELECT COUNT(*) FROM site_content WHERE draft IS NOT NULL")


def clean(v, max_len, multiline):
    v = re.sub(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]", "", (v or "").replace("\r\n", "\n")).strip()
    if not multiline:
        v = re.sub(r"\s*\n\s*", " ", v)
    if len(v) > max_len:
        raise ValueError(f"must be at most {max_len} characters (now {len(v)})")
    return v


def save_draft(db, html, form, user_label):
    """Store edits as drafts. A field left equal to its live value stores nothing; emptying a field restores the original text."""
    flds = fields(html)
    live = values(db)
    try:
        return _save_draft(db, flds, live, form, user_label)
    except _Rollback as r:
        return r.errs, []


def _save_draft(db, flds, live, form, user_label):
    errs, changed = [], []
    with db.tx():
        for f in flds:
            if f["key"] not in form:
                continue
            try:
                v = clean(form.get(f["key"]), f["max"], f["multiline"])
            except ValueError as e:
                errs.append(f"{f['label']} {e}.")
                continue
            current = live.get(f["key"], f["default"])
            row = db.one("SELECT * FROM site_content WHERE key=?", (f["key"],))
            if v == "":
                v = f["default"]                          # empty = back to the original wording
            if v == current and not (row and row["draft"] is not None):
                continue
            if v == current:                              # edit undone: drop the draft
                db.execute("UPDATE site_content SET draft=NULL, updated_at=?, updated_by=? WHERE key=?", (utcnow(), user_label, f["key"]))
                continue
            db.execute("INSERT INTO site_content (key,published,draft,updated_at,updated_by) VALUES (?,NULL,?,?,?) "
                       "ON CONFLICT(key) DO UPDATE SET draft=excluded.draft, updated_at=excluded.updated_at, updated_by=excluded.updated_by",
                       (f["key"], v, utcnow(), user_label))
            changed.append(f["key"])
        for slot, label, _ in IMAGE_SLOTS:
            k = f"img.{slot}"
            if k not in form:
                continue
            raw = (form.get(k) or "").strip()
            if raw and (not raw.isdigit() or not db.one("SELECT 1 FROM media WHERE id=? AND kind='image'", (int(raw),))):
                errs.append(f"{label}: choose an image from the media library.")
                continue
            row = db.one("SELECT * FROM site_content WHERE key=?", (k,))
            cur = (row["published"] if row else None) or ""
            if raw == cur and not (row and row["draft"] is not None):
                continue
            db.execute("INSERT INTO site_content (key,published,draft,updated_at,updated_by) VALUES (?,NULL,?,?,?) "
                       "ON CONFLICT(key) DO UPDATE SET draft=excluded.draft, updated_at=excluded.updated_at, updated_by=excluded.updated_by",
                       (k, raw, utcnow(), user_label))
            changed.append(k)
        if changed and not errs:
            audit("content.draft_saved", "content", None, {"keys": changed})
        elif errs:
            raise _Rollback(errs)
    return errs, changed


class _Rollback(Exception):
    def __init__(self, errs):
        self.errs = errs


def publish(db, user_label):
    rows = db.all("SELECT key FROM site_content WHERE draft IS NOT NULL")
    if not rows:
        return 0
    with db.tx():
        db.execute("UPDATE site_content SET published=draft, draft=NULL, updated_at=?, updated_by=? WHERE draft IS NOT NULL", (utcnow(), user_label))
        audit("content.published", "content", None, {"keys": [r["key"] for r in rows]})
    return len(rows)


def discard(db):
    n = pending_count(db)
    with db.tx():
        db.execute("UPDATE site_content SET draft=NULL WHERE draft IS NOT NULL")
        if n:
            audit("content.drafts_discarded", "content", None, {"count": n})
    return n


# ------------------------------------------------------------------ rendering
def apply_text(html, vals):
    def one(m):
        key, default = m.group(1), m.group(2)
        v = vals.get(key)
        if v is None:
            return default
        return escape(v, quote=False).replace("\n", "<br>")
    return MARK_RE.sub(one, html)


def strip_markers(html):
    return re.sub(r"<!--/?cms[^>]*-->", "", html)


def _icon(name):
    return f'<svg class="icon" aria-hidden="true"><use href="#i-{name}"/></svg>'


def announcement_html(db, settings, cfg=None):
    if settings.get("site.announcements") == "0":
        return ""
    now = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")
    rows = db.all("SELECT * FROM announcements WHERE active=1 AND (starts_at IS NULL OR starts_at<=?) AND (ends_at IS NULL OR ends_at>?) "
                  "ORDER BY id DESC LIMIT 2", (now, now))
    out = []
    for a in rows:
        thumb, tag = "", "Announcement"
        url = a["link_url"] or ""
        m = re.match(r"^/tickets/([A-Za-z0-9-]+)/?$", url)
        ev = db.one("SELECT * FROM events WHERE slug=? AND published=1", (m.group(1),)) if m else None
        if ev:
            tag = "New event"
            fig = _card_image(db, cfg, ev)
            if "is-empty" not in fig:
                thumb = f'<div class="announce__img">{fig}</div>'
        if not thumb:
            thumb = f'<div class="announce__badge">{_icon("megaphone")}</div>'
        btn = ""
        if url:
            btn = (f'<a class="btn btn--primary announce__btn" href="{escape(url, True)}">{escape(a["link_label"] or "Learn more")}'
                   f'<svg class="icon icon--nudge" aria-hidden="true"><use href="#i-arrow"/></svg></a>')
        out.append(f'<aside class="announce glass" role="region" aria-label="Announcement" data-announce="{a["id"]}">{thumb}'
                   f'<div class="announce__body"><span class="announce__tag">{tag}</span><p>{escape(a["message"])}</p></div>{btn}'
                   f'<button class="announce__close" type="button" aria-label="Dismiss announcement">&times;</button></aside>')
    return "".join(out)


def promos_html(db, cfg):
    rows = db.all("SELECT * FROM promos WHERE active=1 ORDER BY sort_order, id")
    if not rows:
        return ""
    cards = []
    for i, p in enumerate(rows):
        m = media_mod.get(db, p["media_id"])
        fig = f'<figure class="media" style="--ar:16/10">{media_mod.picture(cfg, m)}</figure>' if m and m["kind"] == "image" else ""
        btn = (f'<a class="link-arrow" href="{escape(p["button_url"], True)}">{escape(p["button_label"] or "Learn more")}'
               f'<svg class="icon icon--nudge" aria-hidden="true"><use href="#i-arrow"/></svg></a>') if p["button_url"] else ""
        cards.append(f'<article class="project glass reveal" style="--d:{i * 80}ms">{fig}<div class="project__body">'
                     f'<h3 class="card__title">{escape(p["title"])}</h3><p class="card__text">{escape(p["body"])}</p>{btn}</div></article>')
    return ('<section class="section" id="promos" data-view="home" aria-label="Highlights"><div class="projects projects--promos">'
            + "".join(cards) + "</div></section>")


def social_html(settings):
    from .settings import social_links
    links = social_links(settings)
    if not links:
        return ""
    return ('<ul class="footer__social" aria-label="Social media">' +
            "".join(f'<li><a class="footer__link" href="{escape(u, True)}" rel="noopener me" target="_blank">{escape(n)}</a></li>' for n, u in links) + "</ul>")


def contact_html(settings):
    g = settings.get
    items = []
    if g("contact.email"):
        items.append(f'<li>{_icon("mail")}<span><a href="mailto:{escape(g("contact.email"), True)}">{escape(g("contact.email"))}</a></span></li>')
    if g("contact.tickets_email") and g("contact.tickets_email") != g("contact.email"):
        items.append(f'<li>{_icon("mail")}<span>Tickets: <a href="mailto:{escape(g("contact.tickets_email"), True)}">{escape(g("contact.tickets_email"))}</a></span></li>')
    if g("contact.phone"):
        tel = re.sub(r"[^\d+]", "", g("contact.phone"))
        items.append(f'<li>{_icon("users")}<span><a href="tel:{escape(tel, True)}">{escape(g("contact.phone"))}</a></span></li>')
    if g("contact.whatsapp"):
        digits = re.sub(r"\D", "", g("contact.whatsapp"))
        items.append(f'<li>{_icon("arrow")}<span><a href="https://wa.me/{digits}" rel="noopener" target="_blank">Chat on WhatsApp</a></span></li>')
    if g("contact.address"):
        items.append(f'<li>{_icon("pin")}<span>{escape(g("contact.address"))}</span></li>')
    if g("contact.hours"):
        items.append(f'<li>{_icon("calendar")}<span>{escape(g("contact.hours"))}</span></li>')
    return f'<ul class="expect contact-details" aria-label="Contact details">{"".join(items)}</ul>' if items else ""


def _event_when(cfg, e):
    from ..util import nice_date
    return f"{nice_date(e['event_date'])}, {e['event_time']}"


def _is_past(cfg, e):
    from .. import seo
    return seo.event_is_past(cfg, e)


def _card_image(db, cfg, e, eager=False):
    from .. import delivery
    m = media_mod.get(db, e["cover_media_id"])
    if m and m["kind"] == "image":
        return f'<figure class="media" style="--ar:16/10">{media_mod.picture(cfg, m, alt=m["alt"] or e["name"])}</figure>'
    if e["poster_path"]:
        return f'<figure class="media" style="--ar:16/10">{delivery.poster_img(e, sizes="(max-width: 700px) 92vw, 380px", alt=e["name"] + " poster")}</figure>'
    return f'<figure class="media is-empty" style="--ar:16/10" data-slot="{escape(e["name"], True)}"></figure>'


def _ticket_list(db, e):
    rows = visible_categories(db, e) if e["ticketing_enabled"] else []
    if not rows:
        return '<p class="card__text">Ticket details not yet available.</p>'
    return '<ul class="event-card__tickets">' + "".join(
        f'<li><span>{escape(c["name"])} · {escape(fmt_money(c["price_minor"], e["currency"]))}</span><b>{escape(STATE_LABELS[s["state"]])}</b></li>'
        for c, s in rows) + "</ul>"


def events_grid_html(db, cfg):
    """Real published events as discovery cards + category filter chips. Returns (filters_html, grid_html, notice_html) or None."""
    rows = [e for e in public_events(db)]
    if not rows:
        return None
    up = [e for e in rows if not _is_past(cfg, e)]
    past = sorted([e for e in rows if _is_past(cfg, e)], key=lambda e: e["event_date"], reverse=True)
    shown = up + past[:24]
    cats = {c["id"]: c["name"] for c in db.all("SELECT id,name FROM event_categories")}
    cards, used = [], []
    for i, e in enumerate(shown):
        cat = cats.get(e["category_id"]) or "Events"
        past_tag = '<span class="tag tag--quiet">Past event</span>' if e in past else ""
        desc = re.sub(r"\s+", " ", e["description"] or "")[:140]
        cards.append(
            f'<article class="event-card glass reveal" data-cat="{escape(cat, True)}" style="--d:{(i % 4) * 70}ms">{_card_image(db, cfg, e)}'
            f'<div class="event-card__body"><div class="event-card__meta"><span class="tag">{escape(cat)}</span>{past_tag}</div>'
            f'<h2 class="card__title">{escape(e["name"])}</h2>' + (f'<p class="card__text">{escape(desc)}</p>' if desc else "") +
            f'<dl class="event-card__facts"><div>{_icon("calendar")}<dd>{escape(_event_when(cfg, e))}</dd></div>'
            f'<div>{_icon("pin")}<dd>{escape(e["venue"])}</dd></div></dl>'
            + ("" if e in past else _ticket_list(db, e)) +
            f'<a class="event-card__more" href="/events/{escape(e["slug"], True)}">Event details</a>'
            f'<a class="btn {"btn--outline" if e in past else "btn--primary"} event-card__cta" href="/{"events" if e in past else "tickets"}/{escape(e["slug"], True)}">{"View event" if e in past else "Book tickets"}'
            f'<svg class="icon icon--nudge" aria-hidden="true"><use href="#i-arrow"/></svg></a></div></article>')
    used = [r["name"] for r in db.all("SELECT name FROM event_categories ORDER BY sort_order, name")]
    chips = '<button class="filter is-active" type="button" data-filter="All" aria-pressed="true">All</button>' + "".join(
        f'<button class="filter" type="button" data-filter="{escape(c, True)}" aria-pressed="false">{escape(c)}</button>' for c in used)
    filters = f'<div class="filters reveal" role="group" aria-label="Filter events by category">{chips}</div>' if used else ""
    notice = '<p class="notice reveal">Looking for the full list? <a href="/tickets">See all events and buy tickets</a>.</p>'
    return filters, "".join(cards), notice


def featured_html(db, cfg):
    rows = db.all("SELECT * FROM events WHERE published=1 AND featured=1 ORDER BY event_date LIMIT 3")
    if not rows:
        return None
    out = []
    for i, e in enumerate(rows):
        lead = i == 0
        desc = re.sub(r"\s+", " ", e["description"] or "")[:200]
        img = _card_image(db, cfg, e).replace("--ar:16/10", "--ar:4/3" if lead else "--ar:16/10")
        out.append(f'<article class="project{" project--lead has-grad-border" if lead else ""} glass reveal" style="--d:{i * 90}ms">{img}'
                   f'<div class="project__body"><div class="event-card__meta"><span class="tag">Featured event</span></div>'
                   f'<h3 class="card__title">{escape(e["name"])}</h3><p class="card__text">{escape(_event_when(cfg, e) + " · " + e["venue"])}{(" — " + escape(desc)) if desc else ""}</p>'
                   f'<a class="btn btn--primary event-card__cta" href="/tickets/{escape(e["slug"], True)}">Book tickets<svg class="icon icon--nudge" aria-hidden="true"><use href="#i-arrow"/></svg></a></div></article>')
    return '<div class="projects">' + "".join(out) + "</div>"


def apply_images(html, db, cfg, draft=False):
    """Replace a photo slot's <img> with the chosen media item (responsive, with its alt text)."""
    vals = values(db, draft)
    for slot, _, _ in IMAGE_SLOTS:
        mid = vals.get(f"img.{slot}")
        m = media_mod.get(db, mid) if mid else None
        if not m or m["kind"] != "image":
            continue
        pat = re.compile(r'(<figure class="media[^>]*?)(\s+data-slot="[^"]*")?(>)\s*<img\b[^>]*src="/?assets/img/photos/%s\.jpg"[^>]*>' % re.escape(slot))
        html = pat.sub(lambda mm: mm.group(1) + mm.group(3) + str(media_mod.picture(cfg, m)), html, count=1)
    return html


def gallery_html(db, cfg):
    out = []
    for e in db.all("SELECT * FROM events WHERE published=1 AND id IN (SELECT event_id FROM event_gallery) ORDER BY event_date DESC LIMIT 6"):
        rows = db.all("SELECT m.* FROM event_gallery g JOIN media m ON m.id=g.media_id WHERE g.event_id=? ORDER BY g.sort_order, g.id LIMIT 8", (e["id"],))
        items = "".join(f'<div>{media_mod.picture(cfg, m, alt=m["alt"] or e["name"]) if m["kind"] == "image" else media_mod.picture(cfg, m)}</div>' for m in rows)
        out.append(f'<h3><a href="/events/{escape(e["slug"], True)}">{escape(e["name"])}</a></h3><div class="gallery-grid">{items}</div>')
    return "".join(out)


def partner_logos_html(db, cfg, draft=False):
    vals, items = values(db, draft), []
    for n in range(1, 9):
        mid = vals.get(f"img.partner-{n}")
        m = media_mod.get(db, mid) if mid else None
        if m and m["kind"] == "image":
            items.append(f"<li>{media_mod.picture(cfg, m, sizes='160px')}</li>")
    return f'<ul class="partner-logos">{"".join(items)}</ul>' if items else ""


def render(html, db, cfg, settings, draft=False):
    """Apply every CMS feature to the page source. Order matters: images first (before missing-photo handling in seo.py)."""
    html = apply_text(html, values(db, draft))
    html = apply_images(html, db, cfg, draft)
    html = html.replace("<!--cms-slot:announcement-->", announcement_html(db, settings, cfg))
    html = html.replace("<!--cms-slot:promos-->", promos_html(db, cfg))
    html = html.replace("<!--cms-slot:social-->", social_html(settings))
    html = html.replace("<!--cms-slot:contact-details-->", contact_html(settings))
    html = html.replace("<!--cms-slot:partner-logos-->", partner_logos_html(db, cfg, draft))
    html = html.replace("<!--cms-slot:gallery-->", gallery_html(db, cfg) or '<p class="notice">Placeholder: photographs and videos have not been published yet.</p>')
    grid = events_grid_html(db, cfg)
    if grid:
        filters, cards, notice = grid
        html = re.sub(r'<div class="filters reveal"[^>]*>.*?</div>\s*(?=<div class="events-grid")', lambda m: filters, html, count=1, flags=re.S)
        html = re.sub(r'(<div class="events-grid" id="events-grid">).*?(</div>)(\s*<p class="notice reveal">.*?</p>)', lambda m: m.group(1) + cards + m.group(2) + notice, html, count=1, flags=re.S)
    feat = featured_html(db, cfg)
    if feat:
        html = _swap_projects(html, feat)
    html = _home_events(html, db, cfg)
    return strip_markers(html)


def home_events_html(db, cfg, limit=3):
    """Up to three upcoming published events as cards for the homepage, or "" when there are none."""
    ups = [e for e in public_events(db) if not _is_past(cfg, e)][:limit]
    if not ups:
        return ""
    cats = {c["id"]: c["name"] for c in db.all("SELECT id,name FROM event_categories")}
    cards = []
    for i, e in enumerate(ups):
        desc = re.sub(r"\s+", " ", e["description"] or "")[:120]
        cards.append(
            f'<article class="event-card glass reveal" style="--d:{i * 80}ms">{_card_image(db, cfg, e)}'
            f'<div class="event-card__body"><div class="event-card__meta"><span class="tag">{escape(cats.get(e["category_id"]) or "Events")}</span></div>'
            f'<h3 class="card__title">{escape(e["name"])}</h3>' + (f'<p class="card__text">{escape(desc)}</p>' if desc else "") +
            f'<dl class="event-card__facts"><div>{_icon("calendar")}<dd>{escape(_event_when(cfg, e))}</dd></div>'
            f'<div>{_icon("pin")}<dd>{escape(e["venue"])}</dd></div></dl>'
            f'<a class="btn btn--primary event-card__cta" href="/tickets/{escape(e["slug"], True)}">Book tickets'
            f'<svg class="icon icon--nudge" aria-hidden="true"><use href="#i-arrow"/></svg></a></div></article>')
    return ('<div class="events-grid events-grid--home">' + "".join(cards) + '</div>'
            '<p class="notice reveal"><a href="#events">See all events</a></p>')


def _home_events(html, db, cfg):
    """Swap the homepage events placeholder for real events; keep the honest "on the way" panel when there are none."""
    m = re.search(r"<!--home-events-->(.*?)<!--/home-events-->", html, re.S)
    if not m:
        return html
    real = home_events_html(db, cfg)
    return html[:m.start()] + (real or m.group(1)) + html[m.end():]


def _swap_projects(html, feat):
    i = html.index('id="featured"')
    a = html.index('<div class="projects">', i)
    b = html.index("</section>", a)
    return html[:a] + feat + "\n" + html[b:]
