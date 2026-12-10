"""MODULE: publish the public website to a separate static host.

The ticketing app can serve the marketing pages itself (then every change is live the moment you press Publish on a page's
content). When the pages are hosted somewhere else (for example Vercel), this module renders the PUBLISHED version of every
page, collects the images they use, and either hands it to you as a .zip or commits it to the GitHub repository that your
static host deploys. Drafts, admin pages, orders and any private data are never part of the export.
"""
import base64
import hashlib
import io
import json
import re
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

from .. import delivery, seo
from . import media as media_mod
from .ticket_config import public_events

VIEW_FILES = {"home": "index.html", "about": "about/index.html", "events": "events/index.html",
              "services": "services/index.html", "contact": "contact/index.html"}
MEDIA_RE = re.compile(r"/media/(library|posters)/([A-Za-z0-9._-]+)")
MAX_FILE = 25 * 1024 * 1024


class PublishError(Exception):
    pass


def configured(cfg):
    return bool(cfg.publish_repo and cfg.publish_token and re.fullmatch(r"[\w.-]+/[\w.-]+", cfg.publish_repo))


def build(cfg, db):
    """{path: bytes} for the whole public site as it is published right now."""
    files, pages = {}, []
    for view, path in VIEW_FILES.items():
        html = seo.render_site_page(cfg, view, db, draft=False)
        if cfg.static_app_url.startswith("https://"):
            html = html.replace('<meta name="em-app-url" content="">', f'<meta name="em-app-url" content="{cfg.static_app_url}">', 1)
        pages.append(html)
        files[path] = html.encode("utf-8")
    seen = set()
    for html in pages:
        for kind, name in MEDIA_RE.findall(html):
            if (kind, name) in seen:
                continue
            seen.add((kind, name))
            folder = media_mod.folder(cfg) if kind == "library" else Path(cfg.storage_dir) / "posters"
            f = folder / Path(name).name
            if f.is_file() and f.stat().st_size <= MAX_FILE:
                files[f"media/{kind}/{f.name}"] = f.read_bytes()
    events = [e for e in public_events(db) if seo.event_indexable(e)]
    posters = {}
    for e in events:
        p = delivery.poster_urls(cfg, e)
        if p:
            posters[e["id"]] = p["url"]
    files["robots.txt"] = seo.robots_txt(cfg).encode("utf-8")
    files["sitemap.xml"] = seo.sitemap_xml(cfg, events, posters).encode("utf-8")
    return files


def fingerprint(files):
    h = hashlib.sha256()
    for p in sorted(files):
        h.update(p.encode()); h.update(hashlib.sha256(files[p]).digest())
    return h.hexdigest()


def to_zip(files):
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_DEFLATED) as z:
        for p in sorted(files):
            z.writestr(p, files[p])
    return buf.getvalue()


# ----------------------------------------------------------------------------- GitHub (Git Data API: one commit for all files)
def _real_request(method, url, token, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers={
        "Authorization": f"Bearer {token}", "Accept": "application/vnd.github+json", "X-GitHub-Api-Version": "2022-11-28",
        "User-Agent": "event-ministry-publisher", "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read() or b"{}")
    except urllib.error.HTTPError as e:
        raise PublishError({401: "GitHub refused the token (expired or wrong).", 403: "The token is not allowed to write to that repository.",
                            404: "GitHub could not find that repository or branch (check the name and the token's access)."}.get(e.code, f"GitHub returned an error ({e.code})."))
    except (urllib.error.URLError, TimeoutError):
        raise PublishError("Could not reach GitHub. Try again in a minute.")


def _blob_sha(data: bytes):
    return hashlib.sha1(b"blob %d\0" % len(data) + data).hexdigest()


def push_to_github(cfg, files, message, request=None):
    """Commit `files` to the configured repository in ONE commit. Returns {changed, commit, url}. Nothing is pushed if nothing changed."""
    if not configured(cfg):
        raise PublishError("Publishing to GitHub is not set up on this server.")
    req = request or (lambda m, u, b=None: _real_request(m, u, cfg.publish_token, b))
    api = f"https://api.github.com/repos/{cfg.publish_repo}"
    prefix = (cfg.publish_path + "/") if cfg.publish_path else ""
    ref = req("GET", f"{api}/git/ref/heads/{cfg.publish_branch}")
    head = ref["object"]["sha"]
    base_tree = req("GET", f"{api}/git/commits/{head}")["tree"]["sha"]
    existing = {}
    tree = req("GET", f"{api}/git/trees/{base_tree}?recursive=1")
    for it in tree.get("tree", []):
        if it.get("type") == "blob":
            existing[it["path"]] = it["sha"]
    entries = []
    for path, data in sorted(files.items()):
        full = prefix + path
        sha = _blob_sha(data)
        if existing.get(full) == sha:
            continue
        created = req("POST", f"{api}/git/blobs", {"content": base64.b64encode(data).decode(), "encoding": "base64"})
        entries.append({"path": full, "mode": "100644", "type": "blob", "sha": created["sha"]})
    if not entries:
        return {"changed": 0, "commit": head, "url": ""}
    new_tree = req("POST", f"{api}/git/trees", {"base_tree": base_tree, "tree": entries})
    commit = req("POST", f"{api}/git/commits", {"message": message, "tree": new_tree["sha"], "parents": [head]})
    req("PATCH", f"{api}/git/refs/heads/{cfg.publish_branch}", {"sha": commit["sha"], "force": False})
    return {"changed": len(entries), "commit": commit["sha"], "url": f"https://github.com/{cfg.publish_repo}/commit/{commit['sha']}"}
