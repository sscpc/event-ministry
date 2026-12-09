"""Tiny dependency-free SVG/HTML charts for the admin (no inline scripts needed, so the strict admin CSP is kept).
Hover/focus tooltips come from data-tip attributes handled by admin.js; every chart also has a text alternative."""
from html import escape

from markupsafe import Markup

PALETTE = ["#12A66A", "#8fe3b9", "#f3d9a0", "#7fb8e6", "#e07a7a", "#c9a0f0", "#9aa5a0"]


def _nice_max(v):
    if v <= 0:
        return 1
    import math
    p = 10 ** int(math.floor(math.log10(v)))
    for m in (1, 2, 2.5, 5, 10):
        if v <= m * p:
            return m * p
    return v


def area_chart(rows, label, fmt=lambda v: str(v), width=720, height=220, title="Chart"):
    """rows = [(x_label, value)]. Returns an <svg> with a filled line, gridlines, and hover targets."""
    if not rows:
        return Markup('<p class="ad-muted">No data for this period.</p>')
    top = _nice_max(max(v for _, v in rows))
    pad_l, pad_r, pad_t, pad_b = 8, 8, 12, 24
    w, h = width - pad_l - pad_r, height - pad_t - pad_b
    n = len(rows)
    xs = [pad_l + (w * i / (n - 1) if n > 1 else w / 2) for i in range(n)]
    ys = [pad_t + h - (h * v / top) for _, v in rows]
    line = " ".join(f"{x:.1f},{y:.1f}" for x, y in zip(xs, ys))
    area = f"{xs[0]:.1f},{pad_t + h} {line} {xs[-1]:.1f},{pad_t + h}"
    grid = "".join(f'<line x1="{pad_l}" x2="{width - pad_r}" y1="{pad_t + h * k / 4:.1f}" y2="{pad_t + h * k / 4:.1f}" class="ch-grid"/>' for k in range(5))
    step = max(1, n // 6)
    ticks = "".join(f'<text x="{xs[i]:.1f}" y="{height - 6}" class="ch-tick" text-anchor="middle">{escape(str(rows[i][0])[5:])}</text>' for i in range(0, n, step))
    dots = "".join(f'<circle cx="{x:.1f}" cy="{y:.1f}" r="{3.5 if n < 40 else 2.2}" class="ch-dot" tabindex="0" data-tip="{escape(str(l))}: {escape(fmt(v))}"/>'
                   for x, y, (l, v) in zip(xs, ys, rows))
    hit = ""
    desc = f"{label}: {', '.join(f'{l} {fmt(v)}' for l, v in rows[-7:])}"
    return Markup(f'<svg viewBox="0 0 {width} {height}" class="ch ch-area" role="img" aria-label="{escape(title)}. {escape(desc, True)}" preserveAspectRatio="none">'
                  f'<defs><linearGradient id="chg" x1="0" x2="0" y1="0" y2="1"><stop offset="0" stop-color="#12A66A" stop-opacity=".45"/><stop offset="1" stop-color="#12A66A" stop-opacity="0"/></linearGradient></defs>'
                  f'{grid}<polygon points="{area}" fill="url(#chg)"/><polyline points="{line}" class="ch-line"/>{dots}{ticks}'
                  f'<text x="{pad_l}" y="{pad_t - 2}" class="ch-tick">{escape(fmt(top))}</text></svg>')


def hbars(items, fmt=lambda v: str(v), total=None):
    """items = [(label, value, sublabel)] -> accessible HTML bars."""
    if not items:
        return Markup('<p class="ad-muted">Nothing to show yet.</p>')
    top = total or max((v for _, v, _ in items), default=1) or 1
    rows = []
    for l, v, sub in items:
        pct = 0 if top == 0 else min(100, round(100 * v / top))
        rows.append(f'<li><div class="hb-top"><span>{escape(str(l))}{f" <small>{escape(sub)}</small>" if sub else ""}</span><b>{escape(fmt(v))}</b></div>'
                    f'<div class="hb-track" role="img" aria-label="{escape(str(l))}: {pct}%"><i class="hb-fill" style="width:{pct}%"></i></div></li>')
    return Markup(f'<ul class="hbars">{"".join(rows)}</ul>')


def donut(segments, center_label=""):
    """segments = [(label, value)]"""
    total = sum(v for _, v in segments)
    if not total:
        return Markup('<p class="ad-muted">No bookings yet.</p>')
    r, c = 52, 2 * 3.14159265 * 52
    off, parts, legend = 0, [], []
    for i, (l, v) in enumerate(segments):
        if not v:
            continue
        frac = v / total
        col = PALETTE[i % len(PALETTE)]
        parts.append(f'<circle cx="70" cy="70" r="{r}" fill="none" stroke="{col}" stroke-width="16" stroke-dasharray="{frac * c:.2f} {c:.2f}" '
                     f'stroke-dashoffset="{-off * c:.2f}" transform="rotate(-90 70 70)" tabindex="0" data-tip="{escape(l)}: {v} ({round(frac * 100)}%)"/>')
        legend.append(f'<li><i style="background:{col}"></i>{escape(l)} <b>{v}</b></li>')
        off += frac
    return Markup(f'<div class="donut"><svg viewBox="0 0 140 140" role="img" aria-label="Bookings by status">{"".join(parts)}'
                  f'<text x="70" y="68" text-anchor="middle" class="ch-big">{total}</text><text x="70" y="86" text-anchor="middle" class="ch-tick">{escape(center_label)}</text></svg>'
                  f'<ul class="legend">{"".join(legend)}</ul></div>')
