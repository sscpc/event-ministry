"""MODULE: website settings (contact details, social links, SEO, branding, notifications, maintenance).

Stored in site_settings as key/value text. Every field is declared once in FIELDS with its validation, so the admin form,
the validation and the public site all agree. Values are changed only through `save()`, which audits what changed.
"""
import re

from ..db import utcnow
from ..security import PHONE_RE, audit, valid_email

# key, label, group, kind, default, max_len, help
FIELDS = [
    ("contact.email", "Public contact email", "contact", "email", "", 120, "Shown on the Contact page and in search-engine data."),
    ("contact.tickets_email", "Ticketing / support email", "contact", "email", "", 120, "Replies about tickets and orders."),
    ("contact.phone", "Telephone", "contact", "phone", "", 30, "International format, e.g. +94 11 234 5678."),
    ("contact.whatsapp", "WhatsApp number", "contact", "phone", "", 30, "Adds a 'Chat on WhatsApp' link."),
    ("contact.address", "Postal address", "contact", "text", "", 240, ""),
    ("contact.hours", "Opening hours", "contact", "text", "", 120, "e.g. Mon-Fri 9:00-17:00"),
    ("social.facebook", "Facebook page", "social", "url", "", 200, "Full https:// address. Leave blank to hide."),
    ("social.instagram", "Instagram", "social", "url", "", 200, ""),
    ("social.x", "X (Twitter)", "social", "url", "", 200, ""),
    ("social.youtube", "YouTube", "social", "url", "", 200, ""),
    ("social.tiktok", "TikTok", "social", "url", "", 200, ""),
    ("social.linkedin", "LinkedIn", "social", "url", "", 200, ""),
    ("brand.og_media", "Social-sharing image", "branding", "media", "", 10, "Replaces the default 1200x630 preview image (pick from the media library)."),
    ("brand.logo_media", "Logo for search engines", "branding", "media", "", 10, "Square PNG/JPEG, at least 112x112, used in Organization data."),
    ("seo.google_verification", "Google Search Console token", "seo", "token", "", 120, "The content value of the google-site-verification tag."),
    ("seo.bing_verification", "Bing Webmaster token", "seo", "token", "", 120, "The content value of the msvalidate.01 tag."),
    ("notify.email", "Send new-booking alerts to", "notifications", "email", "", 120, "Needs SMTP to be configured. Leave blank for in-dashboard alerts only."),
    ("notify.on_booking", "Email me for every paid booking", "notifications", "bool", "0", 1, ""),
    ("notify.low_stock", "Low-stock alert threshold (tickets left)", "notifications", "int", "10", 5, "Dashboard warns when a category has this many or fewer left."),
    ("legal.entity_name", "Legal entity name", "legal", "text", "", 120, "Shown in the privacy notice and terms. Draft pages show a placeholder until filled in."),
    ("legal.address", "Registered address", "legal", "text", "", 240, ""),
    ("legal.privacy_email", "Privacy contact email", "legal", "email", "", 120, "Where people send data-access, correction and deletion requests."),
    ("site.maintenance", "Maintenance mode", "system", "bool", "0", 1, "Visitors see a 'back soon' page. Admin, payment webhooks, existing orders and ticket checks keep working."),
    ("site.maintenance_message", "Maintenance message", "system", "text", "We are making some improvements and will be back shortly.", 240, ""),
    ("site.announcements", "Show announcement bar", "system", "bool", "1", 1, "Master switch for the announcement bar."),
]
GROUPS = [("contact", "Contact information"), ("social", "Social media links"), ("branding", "Branding assets"),
          ("seo", "Search engine settings"), ("notifications", "Notifications"), ("legal", "Legal details"), ("system", "Site status")]
BY_KEY = {f[0]: f for f in FIELDS}
VIEWS = ("home", "about", "events", "services", "contact")
URL_RE = re.compile(r"^https://[^\s<>\"']{3,}$")
TOKEN_RE = re.compile(r"^[A-Za-z0-9_\-]{0,120}$")


def load(db):
    out = {f[0]: f[4] for f in FIELDS}
    for r in db.all("SELECT key,value FROM site_settings"):
        out[r["key"]] = r["value"]
    return out


def validate(key, raw):
    """Returns (clean_value, error|None)."""
    _, label, _, kind, default, maxlen, _ = BY_KEY[key]
    v = re.sub(r"[\x00-\x08\x0b-\x1f\x7f]", "", (raw or "")).strip()
    if kind == "bool":
        return ("1" if raw in ("1", "on", "true") else "0"), None
    if kind == "int":
        if not v.isdigit() or not (0 <= int(v) <= 10000):
            return default, f"{label}: enter a whole number between 0 and 10000."
        return v, None
    if not v:
        return "", None
    if len(v) > maxlen:
        return v[:maxlen], f"{label} must be at most {maxlen} characters."
    if kind == "email" and not valid_email(v):
        return v, f"{label}: enter a valid email address."
    if kind == "phone" and not PHONE_RE.match(v):
        return v, f"{label}: enter a valid phone number, e.g. +94 11 234 5678."
    if kind == "url" and not URL_RE.match(v):
        return v, f"{label}: enter a full address starting with https://"
    if kind == "token" and not TOKEN_RE.match(v):
        return v, f"{label}: only letters, numbers, - and _ are allowed."
    if kind == "media" and not v.isdigit():
        return "", None
    return v, None


def seo_override_fields():
    for view in VIEWS:
        yield f"seo.title.{view}", f"Page title: {view}", 70
        yield f"seo.desc.{view}", f"Meta description: {view}", 175


def save(db, form, user_label, groups):
    """Validate and store every field in `groups`. Returns a list of error strings (nothing is saved when there are errors)."""
    errs, updates = [], {}
    for key, label, group, kind, default, maxlen, _ in FIELDS:
        if group not in groups:
            continue
        v, e = validate(key, form.get(key, ""))
        if e:
            errs.append(e)
        updates[key] = v
    if "seo" in groups:
        for key, label, maxlen in seo_override_fields():
            v = re.sub(r"\s+", " ", (form.get(key) or "")).strip()
            if len(v) > maxlen:
                errs.append(f"{label} must be at most {maxlen} characters.")
            updates[key] = v
    if errs:
        return errs
    current = load(db)
    changed = []
    with db.tx():
        for k, v in updates.items():
            if current.get(k, BY_KEY[k][4] if k in BY_KEY else "") != v:
                changed.append(k)
                if v == "" and k not in BY_KEY or v == "":
                    db.execute("DELETE FROM site_settings WHERE key=?", (k,))
                else:
                    db.execute("INSERT INTO site_settings (key,value,updated_at,updated_by) VALUES (?,?,?,?) "
                               "ON CONFLICT(key) DO UPDATE SET value=excluded.value, updated_at=excluded.updated_at, updated_by=excluded.updated_by",
                               (k, v, utcnow(), user_label))
        if changed:
            audit("settings.updated", "settings", ",".join(sorted(groups)), {"changed": changed})
    return []


def social_links(s):
    names = [("facebook", "Facebook"), ("instagram", "Instagram"), ("x", "X"), ("youtube", "YouTube"), ("tiktok", "TikTok"), ("linkedin", "LinkedIn")]
    return [(label, s[f"social.{k}"]) for k, label in names if s.get(f"social.{k}")]
