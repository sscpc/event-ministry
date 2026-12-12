"""Stage 09: SEO layer - per-page metadata, canonical URLs, Open Graph, JSON-LD, sitemap and robots.txt.

Everything is generated from the real site copy and the events database (nothing invented). Structured data is only
emitted when the data needed for a valid, truthful result exists (e.g. an Event with no real venue gets no Event markup).
"""
import json
import re
from datetime import datetime, timezone
from html import escape
from pathlib import Path
from zoneinfo import ZoneInfo

from . import delivery
from .modules import cms, media as media_mod, settings as site_settings

SITE_NAME = "Event Ministry"
TAGLINE = "Every Event. A New Experience."
OG_DEFAULT = "/assets/img/og-default.jpg"
OG_DEFAULT_SIZE = (1200, 630)

# View -> (path, title, description). Titles <= ~60 chars, descriptions <= ~160, all taken from the page copy.
VIEWS = {
    "home": ("/", "Event Ministry — Every Event. A New Experience.",
             "Discover, organize, manage and experience events through one digital ecosystem. Event Ministry brings event discovery, ticketing, payments and entry verification together."),
    "about": ("/about", "About Event Ministry — One Ecosystem for Events",
              "Event Ministry brings discovery, ticketing, payments and entry verification into one connected experience for the people who create events and the people who attend them."),
    "events": ("/events", "Our Events — Discover Events Worth Experiencing",
               "Explore the kinds of events Event Ministry brings to life, from live music and business summits to arts evenings and community festivals."),
    "services": ("/services", "What We Do — Event Ticketing & Organizer Tools",
                 "Everything your event needs in one ecosystem: ticketing, payments, entry verification, organizer tools and brand partnerships."),
    "contact": ("/contact", "Contact Event Ministry — Attending, Organizing or Partnering",
                "Tell us what you have in mind: attending, organizing or partnering with Event Ministry. We will point you to the right next step."),
}
VIEW_LABEL = {"home": "Home", "about": "About Us", "events": "Our Events", "services": "What We Do", "contact": "Contact Us"}
PATH_VIEW = {v[0]: k for k, v in VIEWS.items()}

# id -> public URL, used to turn in-page "#about" style links into real, crawlable URLs.
ID_URL = {"home": "/", "about": "/about", "vision": "/about#vision", "who": "/about#who", "events": "/events", "featured": "/events#featured",
          "services": "/services", "how-it-works": "/services#how-it-works", "organizers": "/services#organizers",
          "partners": "/services#partners", "contact": "/contact", "faq": "/contact#faq", "join": "/about#join", "process": "/services#process",
          "gallery": "/events#gallery", "our-partners": "/services#our-partners"}

TBA_RE = re.compile(r"\b(to be announced|to be confirmed|tba|tbc|tbd)\b", re.I)


def abs_url(cfg, path):
    return cfg.base_url + path


def _tz_offset(cfg, date_s, time_s):
    dt = datetime.strptime(f"{date_s} {time_s}", "%Y-%m-%d %H:%M").replace(tzinfo=ZoneInfo(cfg.timezone))
    off = dt.strftime("%z")
    return dt.strftime("%Y-%m-%dT%H:%M:00") + off[:3] + ":" + off[3:]


def short(text, n=155):
    t = re.sub(r"\s+", " ", (text or "")).strip()
    if len(t) <= n:
        return t
    cut = t[:n].rsplit(" ", 1)[0].rstrip(",;:- ")
    return cut + "…"


def _ld(obj):
    # "</" can never appear inside a JSON-LD block (would close the script tag)
    return '<script type="application/ld+json">' + json.dumps(obj, ensure_ascii=False, separators=(",", ":")).replace("</", "<\\/") + "</script>"


# ------------------------------------------------------------------ shared head fragments
def default_image(cfg, db=None, s=None):
    """Site-wide social preview: the media-library image chosen in Settings, else the built-in branded image."""
    if db is not None and s and s.get("brand.og_media"):
        m = media_mod.get(db, s["brand.og_media"])
        if m and m["kind"] == "image":
            return {"url": media_mod.abs_url(cfg, m, 1600 if m["width"] and m["width"] > 1600 else None), "width": min(m["width"], 1600) if m["width"] else None,
                    "height": round(m["height"] * min(m["width"], 1600) / m["width"]) if m["width"] else None}
    return {"url": abs_url(cfg, OG_DEFAULT), "width": OG_DEFAULT_SIZE[0], "height": OG_DEFAULT_SIZE[1]}


def head_tags(cfg, *, title, description, path, image=None, image_alt="", robots="index,follow,max-image-preview:large", jsonld=(), db=None, s=None):
    url = abs_url(cfg, path)
    s = s or {}
    img = image or default_image(cfg, db, s)
    alt = image_alt or f"{SITE_NAME} — {TAGLINE}"
    t = []
    t.append(f'<meta name="description" content="{escape(description, True)}">')
    t.append(f'<meta name="robots" content="{robots}">')
    if robots.startswith("index"):
        t.append(f'<link rel="canonical" href="{escape(url, True)}">')
    t += [f'<meta property="og:site_name" content="{SITE_NAME}">', '<meta property="og:type" content="website">',
          '<meta property="og:locale" content="en_US">',
          f'<meta property="og:title" content="{escape(title, True)}">', f'<meta property="og:description" content="{escape(description, True)}">',
          f'<meta property="og:url" content="{escape(url, True)}">', f'<meta property="og:image" content="{escape(img["url"], True)}">']
    if img.get("width") and img.get("height"):
        t += [f'<meta property="og:image:width" content="{img["width"]}">', f'<meta property="og:image:height" content="{img["height"]}">']
    t += [f'<meta property="og:image:alt" content="{escape(alt, True)}">', '<meta name="twitter:card" content="summary_large_image">',
          f'<meta name="twitter:title" content="{escape(title, True)}">', f'<meta name="twitter:description" content="{escape(description, True)}">',
          f'<meta name="twitter:image" content="{escape(img["url"], True)}">', f'<meta name="twitter:image:alt" content="{escape(alt, True)}">']
    gv = s.get("seo.google_verification") or cfg.google_verification
    bv = s.get("seo.bing_verification") or cfg.bing_verification
    if gv:
        t.append(f'<meta name="google-site-verification" content="{escape(gv, True)}">')
    if bv:
        t.append(f'<meta name="msvalidate.01" content="{escape(bv, True)}">')
    t += [_ld(o) for o in jsonld]
    return "\n".join(t)


def organization(cfg, db=None, s=None):
    s = s or {}
    logo = abs_url(cfg, "/assets/img/apple-touch-icon.png")
    if db is not None and s.get("brand.logo_media"):
        m = media_mod.get(db, s["brand.logo_media"])
        if m and m["kind"] == "image" and (m["width"] or 0) >= 112:
            logo = media_mod.abs_url(cfg, m)
    o = {"@context": "https://schema.org", "@type": "Organization", "@id": cfg.base_url + "/#organization", "name": SITE_NAME,
         "url": cfg.base_url + "/", "logo": logo, "description": VIEWS["home"][2]}
    if s.get("contact.email") or s.get("contact.phone") or s.get("contact.tickets_email"):          # only real details entered in Settings
        cp = {"@type": "ContactPoint", "contactType": "customer support"}
        if s.get("contact.email") or s.get("contact.tickets_email"):
            cp["email"] = s.get("contact.email") or s.get("contact.tickets_email")
        if s.get("contact.phone"):
            cp["telephone"] = s["contact.phone"]
        o["contactPoint"] = cp
    same = [u for _, u in site_settings.social_links(s)]
    if same:
        o["sameAs"] = same
    return o


def website(cfg):
    return {"@context": "https://schema.org", "@type": "WebSite", "@id": cfg.base_url + "/#website", "name": SITE_NAME, "url": cfg.base_url + "/",
            "description": TAGLINE, "publisher": {"@id": cfg.base_url + "/#organization"}, "inLanguage": "en"}


def breadcrumbs(cfg, trail):
    """trail = [(name, path), ...] ending with the current page."""
    return {"@context": "https://schema.org", "@type": "BreadcrumbList",
            "itemListElement": [{"@type": "ListItem", "position": i + 1, "name": n, "item": abs_url(cfg, p)} for i, (n, p) in enumerate(trail)]}


# ------------------------------------------------------------------ marketing pages (served from index.html)
_cache = {}


def _index_source(cfg):
    f = cfg.root / "index.html"
    key = (str(f), f.stat().st_mtime_ns)
    if key not in _cache:
        _cache.clear()
        _cache[key] = f.read_text(encoding="utf-8")
    return _cache[key]


def _photo_picture(cfg, m):
    """<img src="assets/img/photos/x.jpg"> -> <picture> with WebP srcset, but only when the optimised variants exist."""
    tag = m.group(0)
    sm = re.search(r'src="/?assets/img/photos/([\w-]+)\.(?:jpg|jpeg|png)"', tag)
    if not sm:
        return tag
    stem = sm.group(1)
    folder = cfg.root / "assets/img/photos"
    webp = [f"/assets/img/photos/{stem}-{w}.webp {w}w" for w in (480, 960, 1600) if (folder / f"{stem}-{w}.webp").exists()]
    jpg = [f"/assets/img/photos/{stem}-{w}.jpg {w}w" for w in (480, 960, 1600) if (folder / f"{stem}-{w}.jpg").exists()]
    if not webp:
        return tag
    sizes = 'sizes="(max-width: 700px) 92vw, (max-width: 1100px) 50vw, 600px"'
    if jpg:
        tag = re.sub(r'<img ', f'<img srcset="{", ".join(jpg)}" {sizes} ', tag, count=1)
    return f'<picture><source type="image/webp" srcset="{", ".join(webp)}" {sizes}>{tag}</picture>'


def _drop_missing_photos(cfg, html):
    """Photo slots whose file has not been uploaded yet render as the branded empty frame, instead of a request that 404s
    (crawlers report those as broken images)."""
    def one(m):
        if (cfg.root / "assets/img/photos" / m.group(3)).exists():
            return m.group(0)
        return m.group(1) + " is-empty" + m.group(2)
    return re.sub(r'(<figure class="media)([^>]*>)\s*<img\b[^>]*src="/?assets/img/photos/([\w.-]+)"[^>]*>', lambda m: one(m), html)


def view_meta(view, s):
    path, title, desc = VIEWS[view]
    return path, (s.get(f"seo.title.{view}") or title), (s.get(f"seo.desc.{view}") or desc)


def render_site_page(cfg, view, db=None, draft=False):
    html = _index_source(cfg)
    s = site_settings.load(db) if db is not None else {}
    path, title, desc = view_meta(view, s)
    if db is not None:
        html = cms.render(html, db, cfg, s, draft)
    # title + description
    html = re.sub(r"<title>.*?</title>", f"<title>{escape(title)}</title>", html, count=1, flags=re.S)
    html = re.sub(r'<meta name="description"[^>]*>\n?', "", html, count=1)
    # index.html carries STATIC canonical / Open Graph / Twitter tags so a backend-less static deploy still gets link previews. When served by
    # this app they are replaced by the per-page tags built below (otherwise every page would have two canonicals, and /about would
    # canonicalise to the static home URL).
    html = re.sub(r"<!-- Link preview \(.*?-->\n?", "", html, count=1, flags=re.S)
    html = re.sub(r'<link rel="canonical"[^>]*>\n?', "", html)
    html = re.sub(r'<meta (?:property="og:|name="twitter:)[^>]*>\n?', "", html)
    ld = [organization(cfg, db, s), website(cfg)] if view == "home" else [breadcrumbs(cfg, [("Home", "/"), (VIEW_LABEL[view], path)])]
    block = head_tags(cfg, title=title, description=desc, path=path, jsonld=ld, db=db, s=s,
                      robots="noindex,nofollow" if draft else "index,follow,max-image-preview:large")
    vm = {k: dict(zip(("path", "title", "description"), view_meta(k, s))) for k in VIEWS}
    views_json = json.dumps(vm, ensure_ascii=False).replace("</", "<\\/")
    block += f'\n<script type="application/json" id="seo-views">{views_json}</script>'
    html = html.replace("</head>", block + "\n</head>", 1)
    # initial tab is rendered server-side: no flash of the wrong tab, and it works without JavaScript
    def hide(m):
        return m.group(0) if m.group(2) == view else m.group(0).replace(' data-view=', ' hidden data-view=', 1)
    html = re.sub(r'<section\b[^>]*?\bid="([\w-]+)"[^>]*?\bdata-view="(\w+)"[^>]*>', hide, html)
    html = html.replace('<html lang="en" class="no-js">', f'<html lang="en" class="no-js" data-view="{view}">', 1)
    # one <h1> per URL: the first heading of the active tab is the h1, the hero h1 becomes h2 on other tabs
    if view != "home":
        html = re.sub(r'<h1 class="t-display hero__title([^>]*)>(.*?)</h1>', r'<h2 class="t-display hero__title\1>\2</h2>', html, count=1, flags=re.S)
        html = re.sub(r'<h2 (id="%s-title")([^>]*)\bdata-h1\b([^>]*)>(.*?)</h2>' % view, r'<h1 \1\2\3>\4</h1>', html, count=1, flags=re.S)
    # crawlable links: "#about" -> "/about", "#vision" -> "/about#vision"
    html = re.sub(r'href="#([\w-]+)"', lambda m: f'href="{ID_URL[m.group(1)]}"' if m.group(1) in ID_URL else m.group(0), html)
    html = re.sub(r'(href|src)="assets/', r'\1="/assets/', html)
    html = _drop_missing_photos(cfg, html)
    html = re.sub(r"<img\b[^>]*>", lambda m: _photo_picture(cfg, m), html)
    html = html.replace("<!--SEO-NOSCRIPT-->", "")
    return html


# ------------------------------------------------------------------ event pages
def event_is_past(cfg, ev):
    try:
        start = datetime.strptime(f"{ev['event_date']} {ev['event_time']}", "%Y-%m-%d %H:%M").replace(tzinfo=ZoneInfo(cfg.timezone))
    except ValueError:
        return False
    return start < datetime.now(timezone.utc)


def event_indexable(ev):
    return bool(ev["published"]) and not ev["seo_noindex"]


def event_description(ev, nice_date):
    if (ev["description"] or "").strip():
        return short(ev["description"])
    where = ev["venue"] if ev["venue"] and not TBA_RE.search(ev["venue"]) else None
    return short(f"Buy tickets for {ev['name']} on {nice_date(ev['event_date'])}" + (f" at {where}" if where else "") + f". Official ticketing by {SITE_NAME}.")


def event_images(cfg, db, ev):
    """Images that represent an event, best first: cover (media library), poster, then gallery photos. [{url,width,height}]"""
    out = []
    m = media_mod.get(db, ev["cover_media_id"])
    if m and m["kind"] == "image":
        w = min(m["width"] or 1200, 1600)
        out.append({"url": media_mod.abs_url(cfg, m, 1600 if (m["width"] or 0) > 1600 else None), "width": w, "height": round(m["height"] * w / m["width"]) if m["width"] else None})
    p = delivery.poster_urls(cfg, ev)
    if p:
        out.append(p)
    for g in db.all("SELECT m.* FROM event_gallery g JOIN media m ON m.id=g.media_id WHERE g.event_id=? AND m.kind='image' ORDER BY g.sort_order, g.id LIMIT 4", (ev["id"],)):
        w = min(g["width"] or 1200, 1600)
        out.append({"url": media_mod.abs_url(cfg, g, 1600 if (g["width"] or 0) > 1600 else None), "width": w, "height": round(g["height"] * w / g["width"]) if g["width"] else None})
    return out


def event_jsonld(cfg, ev, cats, money_minor_to_str, images=()):
    """Schema.org Event from the database row. Returns None when a truthful, valid Event cannot be described."""
    venue = (ev["venue"] or "").strip()
    if not venue or TBA_RE.search(venue):
        return None                                   # Google requires a real location; never fake one
    place = {"@type": "Place", "name": venue, "address": (ev["venue_address"] or "").strip() or venue}
    d = {"@context": "https://schema.org", "@type": "Event", "name": ev["name"],
         "startDate": _tz_offset(cfg, ev["event_date"], ev["event_time"]),
         "eventStatus": "https://schema.org/EventScheduled", "eventAttendanceMode": "https://schema.org/OfflineEventAttendanceMode",
         "location": place, "url": abs_url(cfg, f"/tickets/{ev['slug']}"),
         "organizer": {"@type": "Organization", "name": SITE_NAME, "url": cfg.base_url + "/"}}
    if (ev["description"] or "").strip():
        d["description"] = short(ev["description"], 500)
    if images:
        d["image"] = [i["url"] for i in images]
    if not event_is_past(cfg, ev):
        offers = []
        for c, s in cats:
            avail = {"on_sale": "InStock", "upcoming": "PreSale", "sold_out": "SoldOut"}.get(s["state"])
            if not avail:
                continue                               # paused / ended: not offered
            o = {"@type": "Offer", "name": c["name"], "price": money_minor_to_str(c["price_minor"]), "priceCurrency": ev["currency"],
                 "availability": "https://schema.org/" + avail, "url": abs_url(cfg, f"/tickets/{ev['slug']}")}
            if c["sales_start"]:
                o["validFrom"] = c["sales_start"]
            offers.append(o)
        if offers:
            d["offers"] = offers
    return d


# ------------------------------------------------------------------ sitemap / robots
def sitemap_xml(cfg, events, posters):
    f = cfg.root / "index.html"
    home_mod = datetime.fromtimestamp(f.stat().st_mtime, timezone.utc).strftime("%Y-%m-%d")
    urls = [(abs_url(cfg, v[0]), home_mod, []) for v in VIEWS.values()]
    urls.append((abs_url(cfg, "/tickets"), max([e["updated_at"][:10] for e in events] or [home_mod]), []))
    for e in events:
        urls.append((abs_url(cfg, f"/tickets/{e['slug']}"), e["updated_at"][:10], [posters[e["id"]]] if posters.get(e["id"]) else []))
    out = ['<?xml version="1.0" encoding="UTF-8"?>',
           '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9" xmlns:image="http://www.google.com/schemas/sitemap-image/1.1">']
    for loc, mod, imgs in urls:
        out.append(f"<url><loc>{escape(loc)}</loc><lastmod>{mod}</lastmod>" +
                   "".join(f"<image:image><image:loc>{escape(i)}</image:loc></image:image>" for i in imgs) + "</url>")
    out.append("</urlset>")
    return "\n".join(out)


def robots_txt(cfg):
    return "\n".join([
        "# Event Ministry - public pages are crawlable; private areas are not.",
        "User-agent: *", "Allow: /", "Allow: /assets/", "Allow: /media/posters/",
        "Disallow: /admin", "Disallow: /account", "Disallow: /orders", "Disallow: /v/", "Disallow: /webhooks/",
        "Disallow: /tickets/*/select", "Disallow: /tickets/*/checkout", "",
        f"Sitemap: {cfg.base_url}/sitemap.xml", ""])


def inline_script_hashes(html: str):
    """SHA-256 CSP tokens for every inline script that actually runs, and for inline event-handler attributes (onload=...).
    Data blocks (application/ld+json, application/json) are not executed and need no hash."""
    import base64
    import hashlib
    out = []

    def tok(text):
        return "sha256-" + base64.b64encode(hashlib.sha256(text.encode("utf-8")).digest()).decode()
    for m in re.finditer(r"<script\b([^>]*)>(.*?)</script>", html, re.S | re.I):
        attrs, body = m.group(1), m.group(2)
        if "src=" in attrs or not body.strip():
            continue
        t = re.search(r'type="([^"]*)"', attrs)
        if t and t.group(1).lower() in ("application/ld+json", "application/json"):
            continue
        out.append(tok(body))
    for m in re.finditer(r"\bon[a-z]+=\"([^\"]*)\"", html):
        out.append(tok(m.group(1).replace("&#39;", "'").replace("&amp;", "&")))
    return sorted(set(out))
