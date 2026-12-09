"""Stage 09: crawl a running Event Ministry site and report SEO problems.   python3 tools/seo_audit.py http://127.0.0.1:5000

Checks every URL in /sitemap.xml: HTTP status, <title>/description length and uniqueness, canonical, robots meta,
exactly one <h1>, image alt text, Open Graph + Twitter tags, JSON-LD validity (required Schema.org properties), plus every
same-site link and asset they reference (broken-link check). Also confirms private URLs send noindex.
This is a local sanity check; it does NOT replace Google's Rich Results Test or Search Console.
"""
import json, re, sys, urllib.error, urllib.request
from urllib.parse import urljoin, urlparse

BASE = (sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:5000").rstrip("/")
problems, notes = [], []


def get(u):
    try:
        r = urllib.request.urlopen(urllib.request.Request(u, headers={"User-Agent": "em-seo-audit"}), timeout=15)
        ct = r.headers.get("Content-Type", "")
        return r.status, (r.read().decode("utf-8", "ignore") if ("text" in ct or "xml" in ct or "json" in ct) else ""), r.headers
    except urllib.error.HTTPError as e:
        return e.code, "", e.headers


def need(obj, keys, where):
    for k in keys:
        if k not in obj or obj[k] in ("", None, []):
            problems.append(f"{where}: JSON-LD missing '{k}'")


def check_ld(o, where):
    t = o.get("@type")
    if o.get("@context") != "https://schema.org":
        problems.append(f"{where}: JSON-LD @context should be https://schema.org")
    if t == "Event":
        need(o, ["name", "startDate", "location", "eventStatus", "eventAttendanceMode", "organizer"], where)
        need(o["location"], ["name", "address"], where + " location")
        if not re.match(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d[+-]\d\d:\d\d$", o.get("startDate", "")):
            problems.append(f"{where}: startDate lacks a timezone offset")
        for of in o.get("offers", []):
            need(of, ["price", "priceCurrency", "availability", "url"], where + " offer")
        if "offers" not in o:
            notes.append(f"{where}: Event has no offers (fine for past/not-for-sale events)")
        if "image" not in o:
            notes.append(f"{where}: Event has no image (add a poster in admin for richer results)")
    elif t == "Organization":
        need(o, ["name", "url", "logo"], where)
    elif t == "WebSite":
        need(o, ["name", "url"], where)
    elif t == "BreadcrumbList":
        need(o, ["itemListElement"], where)
        for i, it in enumerate(o.get("itemListElement", [])):
            if it.get("position") != i + 1 or not it.get("item") or not it.get("name"):
                problems.append(f"{where}: bad breadcrumb item {i + 1}")
    elif t == "ItemList":
        need(o, ["itemListElement"], where)


st, xml, _ = get(BASE + "/sitemap.xml")
if st != 200: sys.exit(f"sitemap.xml -> {st}")
urls = [u.replace("&amp;", "&") for u in re.findall(r"<loc>(.*?)</loc>", xml)]
st, rb, _ = get(BASE + "/robots.txt")
print(f"robots.txt: {st}, sitemap line present: {'Sitemap:' in rb}; sitemap URLs: {len(urls)}")
titles, descs, checked, assets = {}, {}, {}, set()
for u in urls:
    path = urlparse(u).path or "/"
    live = BASE + path
    st, html, hdr = get(live)
    checked[live] = st
    if st != 200: problems.append(f"{path}: HTTP {st}"); continue
    head = html.split("</head>")[0]
    t = (re.search(r"<title>(.*?)</title>", head, re.S) or [None, ""])[1].strip()
    d = (re.search(r'name="description" content="([^"]*)"', head) or [None, ""])[1]
    if not t or len(t) > 70: problems.append(f"{path}: title empty or >70 chars ({len(t)})")
    if not d or len(d) > 175: problems.append(f"{path}: description empty or >175 chars ({len(d)})")
    if t in titles: problems.append(f"{path}: duplicate title with {titles[t]}")
    if d in descs: problems.append(f"{path}: duplicate description with {descs[d]}")
    titles[t], descs[d] = path, path
    can = re.search(r'rel="canonical" href="([^"]+)"', head)
    if not can or urlparse(can.group(1)).path != path: problems.append(f"{path}: canonical missing or wrong ({can and can.group(1)})")
    if "noindex" in head.split('name="robots"')[-1][:60]: problems.append(f"{path}: is in the sitemap but marked noindex")
    visible = re.sub(r"<section\b[^>]*\bhidden\b.*?</section>", "", html, flags=re.S)
    if len(re.findall(r"<h1[ >]", visible)) != 1: problems.append(f"{path}: expected exactly one visible <h1>")
    for prop in ("og:title", "og:description", "og:url", "og:image", "og:image:alt"):
        if f'property="{prop}"' not in head: problems.append(f"{path}: missing {prop}")
    for tw in ("twitter:card", "twitter:image"):
        if f'name="{tw}"' not in head: problems.append(f"{path}: missing {tw}")
    for m in re.finditer(r"<img\b[^>]*>", visible):
        if 'alt="' not in m.group(0): problems.append(f"{path}: <img> without alt: {m.group(0)[:80]}")
    for raw in re.findall(r'<script type="application/ld\+json">(.*?)</script>', head, re.S):
        try: check_ld(json.loads(raw), path)
        except json.JSONDecodeError as e: problems.append(f"{path}: invalid JSON-LD ({e})")
    for ref in re.findall(r'(?:href|src)="([^"#][^"]*)"', html):
        if ref.startswith(("mailto:", "tel:", "data:", "javascript:", "http")) and not ref.startswith(BASE): continue
        full = urljoin(live, ref); p = urlparse(full).path
        if p.startswith(("/admin", "/orders", "/v/")) or "/select" in p or "/checkout" in p: continue
        (assets if re.search(r"\.(css|js|svg|png|jpg|webp|glb|ico)$", p) else set()).add(full)
        if not re.search(r"\.\w+$", p) and full.split("#")[0] not in checked:
            s2, _, _ = get(full.split("#")[0]); checked[full.split("#")[0]] = s2
            if s2 not in (200, 301, 302): problems.append(f"{path}: broken link {ref} -> {s2}")
for a in sorted(assets):
    s2, _, _ = get(a)
    if s2 != 200: problems.append(f"broken asset {a} -> {s2}")
for p, expect in (("/admin/login", "noindex"), ("/orders/lookup", "noindex"), ("/v/x", "noindex"), ("/events.html", "noindex")):
    _, _, h = get(BASE + p)
    if expect not in (h.get("X-Robots-Tag") or ""): problems.append(f"{p}: missing X-Robots-Tag noindex")
print(f"pages checked: {len(urls)}   internal links/assets checked: {len(checked) + len(assets)}")
for n in notes: print("note:", n)
print("PROBLEMS:" if problems else "No problems found.")
for p in problems: print(" -", p)
sys.exit(1 if problems else 0)
