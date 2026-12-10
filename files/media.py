"""MODULE: media library. Images are validated, re-encoded (strips metadata and any hidden payload), and given responsive
JPEG + WebP variants. Videos (MP4/WebM) are validated by signature and stored as-is. Every file is addressed by its record id,
so replacing a file updates every place that uses it."""
import io
import secrets
from html import escape
from pathlib import Path

from markupsafe import Markup
from PIL import Image, ImageOps

from ..db import utcnow

IMAGE_FORMATS = {"JPEG", "PNG", "WEBP", "GIF"}
VIDEO_MAX = 50 * 1024 * 1024
IMAGE_MAX = 12 * 1024 * 1024
WIDTHS = (480, 960, 1600)


class MediaError(ValueError):
    pass


def folder(cfg):
    p = Path(cfg.storage_dir) / "media"
    p.mkdir(parents=True, exist_ok=True)
    return p


def _sniff_video(head: bytes):
    if head[4:8] == b"ftyp":
        return "mp4", "video/mp4"
    if head[:4] == b"\x1a\x45\xdf\xa3":
        return "webm", "video/webm"
    return None, None


def _write_image(cfg, data: bytes):
    """Validate + re-encode. Returns dict(stored_name, mime, size, width, height)."""
    Image.MAX_IMAGE_PIXELS = 40_000_000
    try:
        im = Image.open(io.BytesIO(data))
        if im.format not in IMAGE_FORMATS:
            raise MediaError("Images must be JPEG, PNG, WebP or GIF.")
        im = ImageOps.exif_transpose(im)
        im.load()
    except MediaError:
        raise
    except Exception:
        raise MediaError("That file is not a valid image.")
    alpha = im.mode in ("RGBA", "LA") or (im.mode == "P" and "transparency" in im.info)
    im = im.convert("RGBA" if alpha else "RGB")
    im.thumbnail((2400, 2400), Image.LANCZOS)
    stem = secrets.token_hex(8)
    ext = "png" if alpha else "jpg"
    d = folder(cfg)
    if alpha:
        im.save(d / f"{stem}.png", "PNG", optimize=True)
    else:
        im.save(d / f"{stem}.jpg", "JPEG", quality=86, optimize=True, progressive=True)
    for w in WIDTHS:
        if im.width > w:
            v = im.copy(); v.thumbnail((w, w * 4), Image.LANCZOS)
            v.save(d / f"{stem}-{w}.webp", "WEBP", quality=80, method=4)
            if not alpha:
                v.save(d / f"{stem}-{w}.jpg", "JPEG", quality=82, optimize=True, progressive=True)
    if im.width > 1600:
        im.save(d / f"{stem}.webp", "WEBP", quality=82, method=4)
    return {"stored_name": f"{stem}.{ext}", "mime": "image/png" if alpha else "image/jpeg", "size": (d / f"{stem}.{ext}").stat().st_size,
            "width": im.width, "height": im.height, "kind": "image"}


def _write_video(cfg, data: bytes):
    ext, mime = _sniff_video(data[:16])
    if not ext:
        raise MediaError("Videos must be MP4 or WebM.")
    name = f"{secrets.token_hex(8)}.{ext}"
    (folder(cfg) / name).write_bytes(data)
    return {"stored_name": name, "mime": mime, "size": len(data), "width": None, "height": None, "kind": "video"}


EXT_FORMATS = {"jpg": "JPEG", "jpeg": "JPEG", "png": "PNG", "webp": "WEBP", "gif": "GIF", "mp4": "mp4", "webm": "webm"}


def check_name(name, data: bytes):
    """The extension must be an allowed one AND agree with what the bytes really are (a .jpg that is a PNG, or a .png that is a script, is refused)."""
    ext = Path(name or "").name.rsplit(".", 1)[-1].lower() if "." in Path(name or "").name else ""
    if ext not in EXT_FORMATS:
        raise MediaError("Allowed file types: JPG, PNG, WebP, GIF, MP4 and WebM.")
    vext = _sniff_video(data[:16])[0]
    if vext:
        actual = vext
    else:
        try:
            actual = Image.open(io.BytesIO(data)).format
        except Exception:
            raise MediaError("That file is not a valid image or video.")
    if EXT_FORMATS[ext] != actual:
        raise MediaError("The file extension does not match the file's real type.")


def process(cfg, data: bytes, name=None):
    if not data:
        raise MediaError("Choose a file.")
    check_name(name, data)
    is_video = _sniff_video(data[:16])[0] is not None
    if is_video:
        if len(data) > VIDEO_MAX:
            raise MediaError("Videos must be 50 MB or smaller.")
        return _write_video(cfg, data)
    if len(data) > IMAGE_MAX:
        raise MediaError("Images must be 12 MB or smaller.")
    return _write_image(cfg, data)


def remove_files(cfg, stored_name: str):
    stem = stored_name.rsplit(".", 1)[0]
    for f in folder(cfg).glob(stem + "*"):
        if f.name == stored_name or f.name.startswith(stem + "-") or f.name == stem + ".webp":
            f.unlink(missing_ok=True)


def create(db, cfg, data, original_name, alt, description, event_id, user):
    info = process(cfg, data, original_name)
    now = utcnow()
    mid = db.execute("INSERT INTO media (stored_name,original_name,kind,mime,size_bytes,width,height,alt,description,event_id,created_by,created_at,updated_at) "
                     "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?)",
                     (info["stored_name"], Path(original_name or "upload").name[:120], info["kind"], info["mime"], info["size"], info["width"], info["height"],
                      alt, description, event_id, user["id"] if user else None, now, now)).lastrowid
    return mid


def replace(db, cfg, mid, data, original_name):
    m = db.one("SELECT * FROM media WHERE id=?", (mid,))
    info = process(cfg, data, original_name)
    if info["kind"] != m["kind"]:
        remove_files(cfg, info["stored_name"])
        raise MediaError(f"Replace a {m['kind']} with another {m['kind']}.")
    db.execute("UPDATE media SET stored_name=?, original_name=?, mime=?, size_bytes=?, width=?, height=?, updated_at=? WHERE id=?",
               (info["stored_name"], Path(original_name or "upload").name[:120], info["mime"], info["size"], info["width"], info["height"], utcnow(), mid))
    remove_files(cfg, m["stored_name"])


def usage(db, mid):
    """Where a media item is used (a list of human-readable strings)."""
    s = str(mid)
    out = []
    for r in db.all("SELECT id,name FROM events WHERE cover_media_id=?", (mid,)):
        out.append(f"Cover image of event '{r['name']}'")
    for r in db.all("SELECT e.id,e.name FROM event_gallery g JOIN events e ON e.id=g.event_id WHERE g.media_id=?", (mid,)):
        out.append(f"Gallery of event '{r['name']}'")
    for r in db.all("SELECT title FROM promos WHERE media_id=?", (mid,)):
        out.append(f"Promotion '{r['title']}'")
    for r in db.all("SELECT name FROM partners WHERE media_id=?", (mid,)):
        out.append(f"Logo of partner '{r['name']}'")
    for r in db.all("SELECT key FROM site_content WHERE key LIKE 'img.%' AND COALESCE(published,'')=? OR key LIKE 'img.%' AND COALESCE(draft,'')=?", (s, s)):
        out.append(f"Website image slot '{r['key'][4:]}'")
    for r in db.all("SELECT key FROM site_settings WHERE key IN ('brand.og_media','brand.logo_media') AND value=?", (s,)):
        out.append("Branding: " + ("social-sharing image" if r["key"] == "brand.og_media" else "logo"))
    return out


def delete(db, cfg, mid):
    m = db.one("SELECT * FROM media WHERE id=?", (mid,))
    u = usage(db, mid)
    if u:
        raise MediaError("Still in use: " + "; ".join(u) + ". Remove it from there first.")
    db.execute("DELETE FROM media WHERE id=?", (mid,))
    remove_files(cfg, m["stored_name"])


# ------------------------------------------------------------------ rendering helpers
def url(m, width=None, fmt=None):
    name = m["stored_name"]
    stem, ext = name.rsplit(".", 1)
    if width and m["kind"] == "image":
        return f"/media/library/{stem}-{width}.{fmt or ext}"
    if fmt and m["kind"] == "image":
        return f"/media/library/{stem}.{fmt}"
    return f"/media/library/{name}"


def abs_url(cfg, m, width=None):
    return cfg.base_url + url(m, width)


def variants(cfg, m, fmt):
    stem, ext = m["stored_name"].rsplit(".", 1)
    d = folder(cfg)
    out = [(w, f"/media/library/{stem}-{w}.{fmt}") for w in WIDTHS if (d / f"{stem}-{w}.{fmt}").exists()]
    if fmt == ext:
        out.append((m["width"], f"/media/library/{stem}.{ext}"))
    elif (d / f"{stem}.{fmt}").exists():
        out.append((m["width"], f"/media/library/{stem}.{fmt}"))
    return out


def picture(cfg, m, sizes="(max-width: 700px) 92vw, 600px", cls="", alt=None, eager=False):
    """<picture> with WebP + fallback srcset and intrinsic width/height (no layout shift)."""
    if not m:
        return Markup("")
    a = escape(m["alt"] if alt is None else alt, True)
    if m["kind"] == "video":
        return Markup(f'<video class="{escape(cls)}" src="{url(m)}" controls preload="metadata" playsinline aria-label="{a}"></video>')
    dims = f' width="{m["width"]}" height="{m["height"]}"' if m["width"] else ""
    webp = ", ".join(f"{u} {w}w" for w, u in variants(cfg, m, "webp"))
    orig = ", ".join(f"{u} {w}w" for w, u in variants(cfg, m, m["stored_name"].rsplit(".", 1)[1]))
    ov = variants(cfg, m, m["stored_name"].rsplit(".", 1)[1])
    src = ov[min(1, len(ov) - 1)][1] if ov else url(m)
    img = (f'<img src="{src}" {"srcset=" + chr(34) + orig + chr(34) + " " if orig else ""}sizes="{escape(sizes)}"{dims} alt="{a}" class="{escape(cls)}" '
           f'decoding="async" {"fetchpriority=high" if eager else "loading=lazy"}>')
    if webp:
        return Markup(f'<picture><source type="image/webp" srcset="{webp}" sizes="{escape(sizes)}">{img}</picture>')
    return Markup(img)


def get(db, mid):
    try:
        return db.one("SELECT * FROM media WHERE id=?", (int(mid),)) if mid else None
    except (TypeError, ValueError):
        return None
