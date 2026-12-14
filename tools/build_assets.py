#!/usr/bin/env python3
"""Build minified production assets (Stage 08). Sources stay editable; run this after changing any CSS/JS:

    python3 tools/build_assets.py

Needs esbuild (npm i -g esbuild, or it is found via npx). Produces:
  assets/css/site.min.css     tokens+base+components+layout+sections+responsive in ONE request
  assets/js/{main,scene,earth3d}.min.js
and rewrites the ?v=<hash> cache-busters in index.html so browsers can cache them for a year.
"""
import hashlib, re, shutil, subprocess, sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CSS = ["tokens", "base", "components", "layout", "sections", "responsive", "refine", "cursor", "theme-light"]
JS = ["main", "scene", "earth3d", "cursor", "theme-init"]


def esbuild(args, stdin=None):
    exe = shutil.which("esbuild") or "/opt/npm-tools/node_modules/.bin/esbuild"
    cmd = [exe, *args] if Path(exe).exists() or shutil.which("esbuild") else ["npx", "--yes", "esbuild", *args]
    return subprocess.run(cmd, input=stdin, capture_output=True, text=True, check=True).stdout


def main():
    css = "\n".join((ROOT / f"assets/css/{n}.css").read_text(encoding="utf-8") for n in CSS)
    out = esbuild(["--minify", "--loader=css"], css)
    (ROOT / "assets/css/site.min.css").write_text(out, encoding="utf-8")
    print(f"site.min.css  {len(css):>7,} -> {len(out):>7,} bytes")
    hashes = [hashlib.sha1(out.encode()).hexdigest()[:8]]
    for n in JS:
        src = ROOT / f"assets/js/{n}.js"
        mini = esbuild(["--minify", "--target=es2019", "--loader=js"], src.read_text(encoding="utf-8"))
        (ROOT / f"assets/js/{n}.min.js").write_text(mini, encoding="utf-8")
        hashes.append(hashlib.sha1(mini.encode()).hexdigest()[:8])
        print(f"{n}.min.js  {src.stat().st_size:>7,} -> {len(mini):>7,} bytes")
    h = {"css": hashes[0], **{n: hashes[i + 1] for i, n in enumerate(JS)}}
    idx = ROOT / "index.html"
    s = idx.read_text(encoding="utf-8")
    s = re.sub(r'(assets/css/site\.min\.css)(\?v=\w+)?', rf'\1?v={h["css"]}', s)
    for n in JS:
        s = re.sub(rf'(assets/js/{n}\.min\.js)(\?v=\w+)?', rf'\1?v={h[n]}', s)
    idx.write_text(s, encoding="utf-8")
    print("cache-busters updated:", h)


if __name__ == "__main__":
    sys.exit(main())
