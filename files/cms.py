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
from .ticket_config import public_events

MARK_RE = re.compile(r"<!--cms:([\w.]+)-->(.*?)<!--/cms-->", re.S)

# key -> (label, page group, max length, multiline)
META = {
    "hero.eyebrow": ("Small heading above the title", "home", 80, False), "hero.title_a": ("Title, line 1", "home", 60, False),
    "hero.title_b": ("Title, line 2 (white part)", "home", 40, False), "hero.title_c": ("Title, line 2 (green part)", "home", 40, False),
    "hero.lead": ("Intro paragraph", "home", 300, True), "hero.cta_primary": ("Main button text", "home", 30, False),
    "hero.cta_secondary": ("Second button text", "home", 30, False), "hero.foot": ("Tagline under the buttons", "home", 80, False),
    "home.about_eyebrow": ("About section: small heading", "home", 60, False), "home.about_title": ("About section: title", "home", 140, False),
    "home.about_text": ("About section: paragraph", "home", 500, True), "home.about_link": ("About section: link text", "home", 40, False),
    "home.services_eyebrow": ("What we do: small heading", "home", 60, False), "home.services_title": ("What we do: title", "home", 120, False),
    "home.services_lead": ("What we do: paragraph", "home", 300, True), "home.services_link": ("What we do: button text", "home", 30, False),
    **{f"home.service_{i}_title": (f"What we do: service {i} name", "home", 40, False) for i in range(1, 9)},
    **{f"home.service_{i}_text": (f"What we do: service {i} description", "home", 160, True) for i in range(1, 9)},
    "home.work_eyebrow": ("Featured experiences: small heading", "home", 60, False), "home.work_title": ("Featured experiences: title", "home", 120, False),
    "home.work_lead": ("Featured experiences: paragraph", "home", 300, True),
    "home.work_empty_title": ("Featured experiences: title when nothing is featured yet", "home", 100, False),
    "home.work_empty_text": ("Featured experiences: text when nothing is featured yet", "home", 300, True),
    "home.approach_eyebrow": ("Our approach: small heading", "home", 60, False), "home.approach_title": ("Our approach: title", "home", 120, False),
    "home.approach_lead": ("Our approach: paragraph", "home", 300, True),
    **{f"home.approach_{i}_title": (f"Our approach: stage {i} name", "home", 40, False) for i in range(1, 6)},
    **{f"home.approach_{i}_text": (f"Our approach: stage {i} description", "home", 160, True) for i in range(1, 6)},
    "home.why_eyebrow": ("Why Event Ministry: small heading", "home", 60, False), "home.why_title": ("Why Event Ministry: title", "home", 120, False),
    "home.why_lead": ("Why Event Ministry: paragraph", "home", 300, True),
    **{f"home.why_{i}_title": (f"Why Event Ministry: point {i}", "home", 40, False) for i in range(1, 6)},
    **{f"home.why_{i}_text": (f"Why Event Ministry: point {i} description", "home", 160, True) for i in range(1, 6)},
    "home.partners_eyebrow": ("Partners: small heading", "home", 60, False), "home.partners_title": ("Partners: title", "home", 120, False),
    "home.partners_lead": ("Partners: paragraph", "home", 300, True),
    "home.cta_eyebrow": ("Closing section: small heading", "home", 60, False), "home.cta_title": ("Closing section: title", "home", 120, False),
    "home.cta_text": ("Closing section: paragraph", "home", 300, True), "home.cta_primary": ("Closing section: main button text", "home", 30, False),
    "home.cta_secondary": ("Closing section: second button text", "home", 30, False),
    "about.eyebrow": ("Small heading", "about", 60, False), "about.title": ("Main heading", "about", 160, True),
    "about.lead": ("Introduction", "about", 400, True), "vision.text": ("Vision statement", "about", 300, True),
    "mission.text": ("Mission statement", "about", 300, True),
    "events.title": ("Page heading", "events", 100, False), "events.lead": ("Page introduction", "events", 300, True),
    "featured.title": ("Featured section heading", "events", 100, False),
    "services.title": ("Page heading (new line = line break)", "services", 120, True), "services.lead": ("Page introduction", "services", 300, True),
    "contact.title": ("Page heading", "contact", 100, False), "contact.lead": ("Introduction", "contact", 300, True),
    "footer.desc": ("Footer description", "footer", 200, True), "footer.copy": ("Footer copyright line (after the year)", "footer", 120, False),
}
GROUPS = [("home", "Homepage"), ("about", "About Us"), ("events", "Our Events"), ("services", "What We Do"), ("contact", "Contact Us"), ("footer", "Footer")]
VIEW_OF_GROUP = {g: g for g in ("home", "about", "events", "services", "contact")}
IMAGE_SLOTS = [("about", "About Us photo", "about"), ("event-1", "Event card photo 1", "events"), ("event-2", "Event card photo 2", "events"),
               ("event-3", "Event card photo 3", "events"), ("event-4", "Event card photo 4", "events"),
               ("project-1", "Featured project photo (large)", "events"), ("project-2", "Featured project photo 2", "events"),
               ("project-3", "Featured project photo 3", "events")]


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


def events_grid_html(db, cfg):
    """Real published events as discovery cards + category filter chips. Returns (filters_html, grid_html, notice_html) or None."""
    rows = [e for e in public_events(db)]
    if not rows:
        return None
    up = [e for e in rows if not _is_past(cfg, e)]
    past = sorted([e for e in rows if _is_past(cfg, e)], key=lambda e: e["event_date"], reverse=True)
    shown = (up + past)[:12]
    cats = {c["id"]: c["name"] for c in db.all("SELECT id,name FROM event_categories")}
    cards, used = [], []
    for i, e in enumerate(shown):
        cat = cats.get(e["category_id"]) or "Events"
        if cat not in used:
            used.append(cat)
        past_tag = '<span class="tag tag--quiet">Past event</span>' if e in past else ""
        desc = re.sub(r"\s+", " ", e["description"] or "")[:140]
        cards.append(
            f'<article class="event-card glass reveal" data-cat="{escape(cat, True)}" style="--d:{(i % 4) * 70}ms">{_card_image(db, cfg, e)}'
            f'<div class="event-card__body"><div class="event-card__meta"><span class="tag">{escape(cat)}</span>{past_tag}</div>'
            f'<h2 class="card__title">{escape(e["name"])}</h2>' + (f'<p class="card__text">{escape(desc)}</p>' if desc else "") +
            f'<dl class="event-card__facts"><div>{_icon("calendar")}<dd>{escape(_event_when(cfg, e))}</dd></div>'
            f'<div>{_icon("pin")}<dd>{escape(e["venue"])}</dd></div></dl>'
            f'<a class="btn {"btn--outline" if e in past else "btn--primary"} event-card__cta" href="/tickets/{escape(e["slug"], True)}">{"View event" if e in past else "Book tickets"}'
            f'<svg class="icon icon--nudge" aria-hidden="true"><use href="#i-arrow"/></svg></a></div></article>')
    chips = '<button class="filter is-active" type="button" data-filter="All" aria-pressed="true">All</button>' + "".join(
        f'<button class="filter" type="button" data-filter="{escape(c, True)}" aria-pressed="false">{escape(c)}</button>' for c in used)
    filters = f'<div class="filters reveal" role="group" aria-label="Filter events by category">{chips}</div>' if len(used) > 1 else ""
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


def render(html, db, cfg, settings, draft=False):
    """Apply every CMS feature to the page source. Order matters: images first (before missing-photo handling in seo.py)."""
    html = apply_text(html, values(db, draft))
    html = apply_images(html, db, cfg, draft)
    html = html.replace("<!--cms-slot:announcement-->", announcement_html(db, settings, cfg))
    html = html.replace("<!--cms-slot:promos-->", promos_html(db, cfg))
    html = html.replace("<!--cms-slot:social-->", social_html(settings))
    html = html.replace("<!--cms-slot:contact-details-->", contact_html(settings))
    grid = events_grid_html(db, cfg)
    if grid:
        filters, cards, notice = grid
        html = re.sub(r'<div class="filters reveal"[^>]*>.*?</div>\s*(?=<div class="events-grid")', lambda m: filters, html, count=1, flags=re.S)
        html = re.sub(r'(<div class="events-grid" id="events-grid">).*?(</div>)(\s*<p class="notice reveal">.*?</p>)', lambda m: m.group(1) + cards + m.group(2) + notice, html, count=1, flags=re.S)
    feat = featured_html(db, cfg)
    if feat:
        html = _swap_projects(html, feat)
    html = _home_featured(html, db, cfg)
    html = _home_partners(html, db, cfg)
    return strip_markers(html)


def home_featured_rows(db, cfg, limit=3):
    """Events for the homepage "Featured experiences" section.
    1. Events an administrator marked as featured (upcoming first, then the most recent past ones).
    2. If none are featured, the next upcoming published events.
    Nothing else: no sample or invented projects. Returns [(event_row, is_past), ...]."""
    rows = public_events(db)
    feat = [e for e in rows if e["featured"]]
    if feat:
        up = [e for e in feat if not _is_past(cfg, e)]
        past = sorted([e for e in feat if _is_past(cfg, e)], key=lambda e: (e["event_date"], e["event_time"]), reverse=True)
        return [(e, False) for e in up][:limit] + [(e, True) for e in past][:max(0, limit - len(up))]
    return [(e, False) for e in rows if not _is_past(cfg, e)][:limit]


def home_featured_html(db, cfg, limit=3):
    """Featured experiences as project cards for the homepage, or "" when there is nothing real to show."""
    picks = home_featured_rows(db, cfg, limit)
    if not picks:
        return ""
    cats = {c["id"]: c["name"] for c in db.all("SELECT id,name FROM event_categories")}
    n = len(picks)
    cards = []
    for i, (e, past) in enumerate(picks):
        lead = i == 0
        ratio = "4/3" if lead and n == 3 else ("21/9" if n == 1 else "16/10")
        img = _card_image(db, cfg, e).replace("--ar:16/10", f"--ar:{ratio}", 1)
        desc = re.sub(r"\s+", " ", e["description"] or "").strip()
        desc = (desc[:157].rsplit(" ", 1)[0] + "…") if len(desc) > 160 else desc
        tags = f'<span class="tag">{escape(cats.get(e["category_id"]) or "Event")}</span>'
        tags += '<span class="tag tag--quiet">Past event</span>' if past else ""
        if past:
            cta = (f'<a class="link-arrow" href="/tickets/{escape(e["slug"], True)}">View event'
                   f'<svg class="icon icon--nudge" aria-hidden="true"><use href="#i-arrow"/></svg></a>')
        else:
            cta = (f'<a class="btn btn--primary event-card__cta" href="/tickets/{escape(e["slug"], True)}">Book tickets'
                   f'<svg class="icon icon--nudge" aria-hidden="true"><use href="#i-arrow"/></svg></a>')
        cards.append(
            f'<article class="project{" project--lead has-grad-border" if lead else ""} glass reveal" style="--d:{i * 90}ms">{img}'
            f'<div class="project__body"><div class="event-card__meta">{tags}</div><h3 class="card__title">{escape(e["name"])}</h3>'
            f'<dl class="event-card__facts"><div>{_icon("calendar")}<dd>{escape(_event_when(cfg, e))}</dd></div>'
            f'<div>{_icon("pin")}<dd>{escape(e["venue"])}</dd></div></dl>'
            + (f'<p class="card__text">{escape(desc)}</p>' if desc else "") + f'{cta}</div></article>')
    return (f'<div class="projects projects--home projects--n{n}">' + "".join(cards) + '</div>'
            '<p class="notice reveal"><a href="#events">See all events</a></p>')


def _home_featured(html, db, cfg):
    """Swap the homepage placeholder for real featured events; keep the honest "on its way" panel when there are none."""
    m = re.search(r"<!--home-featured-->(.*?)<!--/home-featured-->", html, re.S)
    if not m:
        return html
    real = home_featured_html(db, cfg)
    return html[:m.start()] + (real or m.group(1)) + html[m.end():]


def home_partners_rows(db):
    """Only partners an administrator has marked as verified AND chose to show. Nothing is ever shown by default."""
    return db.all("SELECT * FROM partners WHERE verified=1 AND active=1 ORDER BY sort_order, name COLLATE NOCASE, id")


def home_partners_html(db, cfg):
    out = []
    for p in home_partners_rows(db):
        m = media_mod.get(db, p["media_id"]) if p["media_id"] else None
        if m and m["kind"] == "image":
            inner = f'<span class="partner__logo">{media_mod.picture(cfg, m, alt=p["name"])}</span>'
        else:
            inner = f'<span class="partner__name">{escape(p["name"])}</span>'
        if p["website_url"]:
            inner = f'<a class="partner__link" href="{escape(p["website_url"], True)}" rel="noopener" target="_blank" aria-label="{escape(p["name"], True)} (opens in a new tab)">{inner}</a>'
        out.append(f'<li class="partner glass" title="{escape(p["name"], True)}">{inner}</li>')
    return "".join(out)


def _home_partners(html, db, cfg):
    """Fill the partners list with verified partners. With none, the whole section is removed (no placeholders)."""
    items = home_partners_html(db, cfg)
    if items:
        return re.sub(r"<!--home-partners-->.*?<!--/home-partners-->", lambda m: items, html, count=1, flags=re.S)
    return re.sub(r'\n?<section class="section" id="home-partners".*?</section>\n?', "\n", html, count=1, flags=re.S)


def _swap_projects(html, feat):
    i = html.index('id="featured"')
    a = html.index('<div class="projects">', i)
    b = html.index("</section>", a)
    return html[:a] + feat + "\n" + html[b:]
