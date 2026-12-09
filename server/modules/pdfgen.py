"""MODULE: PDF ticket generation.

One PDF per ticket, drawn with reportlab. The layout takes its colours from the event's brand settings and uses the
event poster when one is uploaded (otherwise it paints generated branded artwork), with the QR presented inside a
branded frame on a tear-off stub. Generation is deterministic from database records; PDFs are cached on disk and
rebuilt on demand if the file is missing.
"""
import hashlib
import io
import os
import zipfile
from pathlib import Path

from PIL import Image
from reportlab.lib import colors
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas

from ..util import nice_date
from . import qrcodes

W, H = 640, 280
STATIC = Path(__file__).resolve().parent.parent / "static"
_FONT_DIRS = ["/usr/share/fonts/truetype/dejavu", "/usr/share/fonts/dejavu", "/Library/Fonts", "C:/Windows/Fonts"]
_fonts = {}


def _fonts_ready():
    """Register Unicode-capable fonts (DejaVu) so non-ASCII attendee names print; fall back to Helvetica."""
    if _fonts:
        return _fonts
    names = {"r": "DejaVuSans.ttf", "b": "DejaVuSans-Bold.ttf", "m": "DejaVuSansMono.ttf"}
    for key, fn in names.items():
        for d in _FONT_DIRS:
            p = os.path.join(d, fn)
            if os.path.exists(p):
                pdfmetrics.registerFont(TTFont("EM-" + key, p)); _fonts[key] = "EM-" + key; break
    if len(_fonts) < 3:
        _fonts.update({"r": "Helvetica", "b": "Helvetica-Bold", "m": "Courier"})
    return _fonts


def _lum(hexc):
    c = colors.HexColor(hexc)
    return 0.2126 * c.red + 0.7152 * c.green + 0.0722 * c.blue


def _wrap(text, font, size, width, max_lines):
    words, lines, cur = (text or "").split(), [], ""
    for w in words:
        t = (cur + " " + w).strip()
        if pdfmetrics.stringWidth(t, font, size) <= width:
            cur = t
        else:
            if cur:
                lines.append(cur)
            while pdfmetrics.stringWidth(w, font, size) > width and len(w) > 1:      # break an over-long word
                k = len(w)
                while k > 1 and pdfmetrics.stringWidth(w[:k], font, size) > width:
                    k -= 1
                lines.append(w[:k]); w = w[k:]
            cur = w
    if cur:
        lines.append(cur)
    if len(lines) > max_lines:
        lines = lines[:max_lines]
        last = lines[-1]
        while last and pdfmetrics.stringWidth(last + "…", font, size) > width:
            last = last[:-1]
        lines[-1] = last + "…"
    return lines


def _poster(cfg, event):
    if not event["poster_path"]:
        return None
    p = Path(cfg.storage_dir) / "posters" / Path(event["poster_path"]).name
    if not p.exists():
        return None
    try:
        im = Image.open(p).convert("RGB")
    except Exception:
        return None
    tw, th = 200, H                                              # cover-crop to the poster panel
    r = max(tw / im.width, th / im.height)
    nw, nh = int(im.width * r * 3), int(im.height * r * 3)
    im = im.resize((nw, nh), Image.LANCZOS)
    l, t = (nw - tw * 3) // 2, (nh - th * 3) // 2
    return ImageReader(im.crop((l, t, l + tw * 3, t + th * 3)))


def _artwork(c, event, x, y, w, h):
    """Generated branded artwork used when no poster has been uploaded."""
    c.saveState()
    p = c.beginPath(); p.rect(x, y, w, h); c.clipPath(p, stroke=0, fill=0)
    c.linearGradient(x, y + h, x + w, y, (colors.HexColor(event["brand_primary"]), colors.HexColor(event["brand_bg"])), (0, 1))
    c.setFillColor(colors.HexColor(event["brand_accent"]))
    for cx, cy, r, a in ((x + w * .85, y + h * .8, 90, .22), (x + w * .1, y + h * .25, 120, .14), (x + w * .6, y + h * .05, 60, .18)):
        c.setFillAlpha(a); c.circle(cx, cy, r, stroke=0, fill=1)
    c.setFillColor(colors.white); c.setFillAlpha(.1)
    c.setFont(_fonts["b"], 120)
    c.drawCentredString(x + w / 2, y + h / 2 - 36, event["ticket_prefix"])
    c.restoreState()


def render_ticket_pdf(cfg, event, ticket) -> bytes:
    F = _fonts_ready()
    buf = io.BytesIO()
    c = canvas.Canvas(buf, pagesize=(W, H))
    c.setTitle(f"Ticket {ticket['ticket_number']} - {event['name']}")
    c.setAuthor("Event Ministry"); c.setSubject("Event ticket")
    bg, prim, acc = event["brand_bg"], event["brand_primary"], event["brand_accent"]
    light = _lum(bg) > 0.6
    fg = colors.HexColor("#0B0F0D") if light else colors.white
    muted = colors.HexColor("#4B5A52") if light else colors.HexColor("#A3B3A9")

    # card
    c.saveState()
    clip = c.beginPath(); clip.roundRect(0, 0, W, H, 16); c.clipPath(clip, stroke=0, fill=0)
    c.setFillColor(colors.HexColor(bg)); c.rect(0, 0, W, H, stroke=0, fill=1)

    # poster panel
    img = _poster(cfg, event)
    if img:
        c.drawImage(img, 0, 0, 200, H)
    else:
        _artwork(c, event, 0, 0, 200, H)
    c.saveState(); c.setFillColor(colors.black)                                   # soft shade under the logo (stepped alpha: PDF shadings ignore alpha)
    for i in range(14):
        c.setFillAlpha(.05); c.rect(0, 0, 200, 100 - i * 6.5, stroke=0, fill=1)
    c.restoreState()
    try:
        c.drawImage(str(STATIC / "logo-full.png"), 16, 14, width=86, height=86 * 304 / 900, mask="auto")
    except Exception:
        pass
    c.setFillColor(colors.HexColor(acc)); c.rect(200, 0, 4, H, stroke=0, fill=1)

    # centre: event details
    x0, xr = 226, 466
    c.setFillColor(colors.HexColor(prim)); c.roundRect(x0, H - 44, pdfmetrics.stringWidth(ticket["category_name"].upper(), F["b"], 9) + 22, 20, 10, stroke=0, fill=1)
    c.setFillColor(colors.white); c.setFont(F["b"], 9); c.drawString(x0 + 11, H - 37.5, ticket["category_name"].upper()[:40])
    size = 26
    while size > 15 and pdfmetrics.stringWidth(event["name"], F["b"], size) > (xr - x0) * 1.8:      # shrink long names to fit two lines
        size -= 1
    lines = _wrap(event["name"], F["b"], size, xr - x0, 2)
    c.setFillColor(fg); c.setFont(F["b"], size)
    y = H - 72
    for ln in lines:
        c.drawString(x0, y, ln); y -= size * 1.12
    y -= 8
    for label, value in (("DATE", nice_date(event["event_date"])), ("TIME", event["event_time"]), ("VENUE", event["venue"])):
        c.setFillColor(muted); c.setFont(F["b"], 7); c.drawString(x0, y, label)
        c.setFillColor(fg); c.setFont(F["r"], 10.5)
        vl = _wrap(value, F["r"], 10.5, xr - x0 - 56, 2)
        for i, v in enumerate(vl):
            c.drawString(x0 + 56, y - (0.5 if i == 0 else 0) - i * 12, v)
        y -= 14 + (len(vl) - 1) * 12
    if ticket["attendee_name"]:
        y -= 4
        c.setFillColor(muted); c.setFont(F["b"], 7); c.drawString(x0, y, "ATTENDEE")
        c.setFillColor(fg); c.setFont(F["b"], 12)
        for i, v in enumerate(_wrap(ticket["attendee_name"], F["b"], 12, xr - x0 - 56, 1)):
            c.drawString(x0 + 56, y - .5, v)
    # essential info
    if event["info"]:
        c.setFillColor(muted); c.setFont(F["r"], 7.2)
        for i, ln in enumerate(_wrap(event["info"], F["r"], 7.2, xr - x0, 3)):
            c.drawString(x0, 40 - i * 9.5, ln)
    c.setFillColor(colors.HexColor(acc)); c.setFont(F["m"], 8.5); c.drawString(x0, 14, ticket["ticket_number"])

    # perforation
    c.setStrokeColor(muted); c.setDash(3, 4); c.setLineWidth(.8); c.line(482, 12, 482, H - 12); c.setDash()

    # QR stub with branded frame
    fx, fy, fw, fh = 494, 30, 134, 190
    c.setFillColor(colors.HexColor(prim)); c.setFillAlpha(.18); c.roundRect(fx, fy, fw, fh, 14, stroke=0, fill=1); c.setFillAlpha(1)
    c.setStrokeColor(colors.HexColor(acc)); c.setLineWidth(1.6); c.roundRect(fx, fy, fw, fh, 14, stroke=1, fill=0)
    c.setLineWidth(3.2)                                                           # corner brackets
    L = 16
    for (cx, cy, dx, dy) in ((fx + 8, fy + fh - 8, 1, -1), (fx + fw - 8, fy + fh - 8, -1, -1), (fx + 8, fy + 8, 1, 1), (fx + fw - 8, fy + 8, -1, 1)):
        c.line(cx, cy, cx + dx * L, cy); c.line(cx, cy, cx, cy + dy * L)
    c.setFillColor(fg); c.setFont(F["b"], 8); c.drawCentredString(fx + fw / 2, fy + fh - 25, "SCAN AT ENTRY")
    qs = 102
    qx, qy = fx + (fw - qs - 14) / 2 + 0, fy + 52
    c.setFillColor(colors.white); c.roundRect(fx + (fw - qs - 14) / 2, qy - 7, qs + 14, qs + 14, 8, stroke=0, fill=1)
    qrcodes.draw_qr(c, qrcodes.token_url(cfg.base_url, ticket["qr_token"]), fx + (fw - qs) / 2, qy, qs)
    c.setFillColor(fg); c.setFont(F["m"], 7.2); c.drawCentredString(fx + fw / 2, fy + 34, ticket["ticket_number"])
    c.setFillColor(muted); c.setFont(F["r"], 6.6); c.drawCentredString(fx + fw / 2, fy + 22, "ADMIT ONE · SINGLE ENTRY")
    c.setFillColor(muted); c.setFont(F["r"], 6.6); c.drawCentredString(fx + fw / 2, 14, "eventministry · ticket " + ticket["ticket_number"][-4:])
    c.restoreState()
    c.showPage(); c.save()
    return buf.getvalue()


# ------------------------------------------------------------------ storage
def pdf_path(cfg, ticket) -> Path:
    return Path(cfg.storage_dir) / "tickets" / str(ticket["event_id"]) / f"{ticket['ticket_number']}.pdf"


def ensure_pdf(db, cfg, ticket, force=False) -> Path:
    """Return the path to the ticket PDF, creating it if needed. Only tickets that exist (i.e. verified payment) can be rendered."""
    p = pdf_path(cfg, ticket)
    if p.exists() and not force:
        return p
    event = db.one("SELECT * FROM events WHERE id=?", (ticket["event_id"],))
    data = render_ticket_pdf(cfg, event, ticket)
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_bytes(data)
    os.replace(tmp, p)
    db.execute("UPDATE tickets SET pdf_path=?, pdf_sha256=? WHERE id=?", (str(p.relative_to(cfg.storage_dir)), hashlib.sha256(data).hexdigest(), ticket["id"]))
    return p


def ensure_order_pdfs(db, cfg, order_id):
    return [ensure_pdf(db, cfg, t) for t in db.all("SELECT * FROM tickets WHERE order_id=? AND status!='void' ORDER BY ticket_number", (order_id,))]


def order_zip(db, cfg, order) -> bytes:
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for t in db.all("SELECT * FROM tickets WHERE order_id=? AND status!='void' ORDER BY ticket_number", (order["id"],)):
            z.write(ensure_pdf(db, cfg, t), arcname=f"{t['ticket_number']}.pdf")
    return buf.getvalue()
