"""Asset delivery (Stage 08): cache-busted URLs, long-lived caching for static files, gzip for text,
and responsive poster images (srcset). Behind nginx/Cloudflare you can let the proxy compress instead;
this keeps the standalone server fast on slow mobile networks.
"""
import gzip
import hashlib
from html import escape
from pathlib import Path

from flask import request
from markupsafe import Markup

_gz_cache = {}
COMPRESSIBLE = ("text/html", "text/css", "application/javascript", "text/javascript", "application/json", "image/svg+xml", "text/csv")
LONG = (".glb", ".jpg", ".jpeg", ".png", ".webp", ".svg", ".woff2", ".json")


def asset_url(cfg, path: str) -> str:
    """'/assets/css/site.min.css' -> '/assets/css/site.min.css?v=<mtime>' so a changed file is never served stale."""
    for root, prefix in ((cfg.root / "assets", "/assets/"), (Path(__file__).parent / "static", "/ticketing-static/")):
        if path.startswith(prefix):
            f = root / path[len(prefix):]
            if f.exists():
                return f"{path}?v={int(f.stat().st_mtime):x}"
    return path


def cache_and_compress(resp):
    path = request.path
    # --- caching -------------------------------------------------------------------------------
    if request.method == "GET" and resp.status_code == 200 and (path.startswith(("/assets/", "/ticketing-static/", "/media/posters/", "/media/library/"))):
        if "v" in request.args or path.startswith(("/media/posters/", "/media/library/")):
            resp.headers["Cache-Control"] = "public, max-age=31536000, immutable"       # URL changes when content changes
        elif path.endswith(LONG):
            resp.headers["Cache-Control"] = "public, max-age=604800"
        else:
            resp.headers["Cache-Control"] = "public, max-age=3600, must-revalidate"
    elif request.method == "GET" and resp.status_code == 200 and path in ("/", "/index.html", "/events.html", "/design-system.html"):
        resp.headers["Cache-Control"] = "no-cache"                                       # always revalidate the HTML (ETag)
    # --- gzip ----------------------------------------------------------------------------------
    ctype = (resp.mimetype or "")
    if (resp.status_code == 200 and ctype in COMPRESSIBLE and "gzip" in request.headers.get("Accept-Encoding", "")
            and "Content-Encoding" not in resp.headers and (resp.direct_passthrough or not resp.is_streamed)):
        resp.direct_passthrough = False
        data = resp.get_data()
        if len(data) >= 1024:
            key = hashlib.sha1(data).hexdigest()
            z = _gz_cache.get(key)
            if z is None:
                z = gzip.compress(data, 6, mtime=0)
                if len(_gz_cache) > 200:
                    _gz_cache.clear()
                _gz_cache[key] = z
            resp.set_data(z)
            resp.headers["Content-Encoding"] = "gzip"
            resp.headers["Content-Length"] = str(len(z))
        resp.headers.add("Vary", "Accept-Encoding")
    return resp


# ---------------------------------------------------------------- responsive posters
def poster_variants(name: str):
    """Poster uploads are stored as <name>.jpg plus -640 and -1200 widths. Older uploads just have the original."""
    stem = name[:-4] if name.endswith(".jpg") else name
    return stem


def poster_img(event, sizes="(max-width: 700px) 92vw, 420px", cls="", alt="", eager=False):
    """<img> with srcset so phones download a ~640px image instead of the 2000px original; width/height prevent layout shift."""
    if not event["poster_path"]:
        return Markup("")
    name = event["poster_path"]
    stem = poster_variants(name)
    from flask import g
    folder = Path(g.cfg.storage_dir) / "posters"
    srcs = [f"/media/posters/{stem}-{w}.jpg {w}w" for w in (640, 1200) if (folder / f"{stem}-{w}.jpg").exists()]
    srcs.append(f"/media/posters/{name} 2000w")
    dims = ""
    try:
        from PIL import Image
        with Image.open(folder / name) as im:
            dims = f' width="{im.width}" height="{im.height}"'
    except Exception:
        pass
    src = f"/media/posters/{stem}-640.jpg" if (folder / f"{stem}-640.jpg").exists() else f"/media/posters/{name}"
    webp = [f"/media/posters/{stem}-{w}.webp {w}w" for w in (640, 1200) if (folder / f"{stem}-{w}.webp").exists()]
    if (folder / f"{stem}.webp").exists():
        webp.append(f"/media/posters/{stem}.webp 2000w")
    img = (f'<img src="{escape(src)}" srcset="{escape(", ".join(srcs))}" sizes="{escape(sizes)}"{dims} alt="{escape(alt)}" class="{escape(cls)}" '
           f'decoding="async" {"fetchpriority=high" if eager else "loading=lazy"}>')
    if not webp:
        return Markup(img)
    return Markup(f'<picture><source type="image/webp" srcset="{escape(", ".join(webp))}" sizes="{escape(sizes)}">{img}</picture>')


def poster_urls(cfg, event):
    """Absolute URLs + pixel size of the best social-preview poster (1200px variant if present), or None."""
    if not event["poster_path"]:
        return None
    name = event["poster_path"]
    stem = poster_variants(name)
    folder = Path(cfg.storage_dir) / "posters"
    best = f"{stem}-1200.jpg" if (folder / f"{stem}-1200.jpg").exists() else name
    w = h = None
    try:
        from PIL import Image
        with Image.open(folder / best) as im:
            w, h = im.size
    except Exception:
        pass
    return {"url": f"{cfg.base_url}/media/posters/{best}", "width": w, "height": h}
