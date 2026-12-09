"""Stage 09: make responsive WebP/JPEG variants of the client photographs in assets/img/photos/.

Drop the originals there (about.jpg, event-1.jpg ... see README.txt), run:  python3 tools/optimize_images.py
For each <name>.jpg|png it writes <name>-480/-960/-1600 as .webp and .jpg (never upscaling). The site then serves
<picture> with WebP + srcset automatically (server/seo.py); the original name stays as the fallback.
"""
import sys
from pathlib import Path
from PIL import Image

FOLDER = Path(__file__).resolve().parent.parent / "assets/img/photos"
WIDTHS = (480, 960, 1600)


def main():
    n = 0
    for src in sorted(FOLDER.glob("*")):
        if src.suffix.lower() not in (".jpg", ".jpeg", ".png") or any(src.stem.endswith(f"-{w}") for w in WIDTHS):
            continue
        with Image.open(src) as im:
            im = im.convert("RGB")
            for w in WIDTHS:
                if im.width < w and w != WIDTHS[0]:
                    continue
                v = im.copy()
                if v.width > w:
                    v.thumbnail((w, w * 4), Image.LANCZOS)
                v.save(FOLDER / f"{src.stem}-{w}.webp", "WEBP", quality=78, method=5)
                v.save(FOLDER / f"{src.stem}-{w}.jpg", "JPEG", quality=80, optimize=True, progressive=True)
                n += 1
        print("optimised", src.name)
    print(f"{n} variants written" if n else "no source photos found (nothing to do)")


if __name__ == "__main__":
    sys.exit(main())
