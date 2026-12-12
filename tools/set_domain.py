#!/usr/bin/env python3
"""Point the static page (link preview, canonical address) at your own domain.

    python3 tools/set_domain.py yourdomain.lk
"""
import re, sys
from pathlib import Path

if len(sys.argv) != 2:
    sys.exit(__doc__)
domain = re.sub(r"^https?://", "", sys.argv[1].strip()).strip("/").lower()
if not re.fullmatch(r"[a-z0-9-]+(\.[a-z0-9-]+)+", domain):
    sys.exit("That does not look like a domain name.")
page = Path(__file__).resolve().parent.parent / "index.html"
html = page.read_bytes().decode("utf-8")
current = re.search(r'<link rel="canonical" href="(https://[^/"]+)', html)
if not current:
    sys.exit("No canonical address found in index.html.")
page.write_bytes(html.replace(current.group(1), "https://" + domain).encode("utf-8"))
print(f"{current.group(1)} -> https://{domain} ({html.count(current.group(1))} places)")
