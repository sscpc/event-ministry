# Stage 04 — Light Mode typography and text colour

Dark Mode is the default and unchanged. View Light Mode with `?theme=light` (remembered); return with `?theme=dark`.

## Tokens (assets/css/theme-light.css)
Headings #111827 (`--text-heading`), subheadings #1F2937 (`--text-subheading`), body #475569 (`--text-2`),
secondary #5B6B80 (`--text-3`), highlight/link #047A4A, success #036640, warning #92400E, error #B42318,
info #0369A1, placeholder #5E6E83, disabled #94A3B8.

## Modified files (includes Stage 03, which was not yet in the main project)
- 404.html
- assets/css/site.min.css
- assets/css/theme-light.css
- docs/STAGE-04-TYPOGRAPHY.md
- docs/STAGE-03-LIGHT-MODE.md
- tools/build_assets.py
- assets/js/theme-init.js
- assets/js/scene.min.js
- assets/js/theme-init.min.js
- assets/js/scene.js
- assets/css/tokens.css
- assets/img/light/sky-day-1600.webp
- assets/img/light/sky-day-800.webp
- events.html
- index.html
- server/static/account.css
- server/static/admin.css
- server/static/ticketing.css
- server/templates/admin/base.html
- server/templates/public/base.html
- server/templates/public/inquiry.html
- docs/STAGE-04-TYPOGRAPHY.md
- docs/STAGE-03-LIGHT-MODE.md
- tools/build_assets.py
- assets/js/theme-init.js
- assets/js/scene.min.js
- assets/js/theme-init.min.js
- assets/js/scene.js
- assets/css/tokens.css
- assets/img/light/sky-day-1600.webp
- assets/img/light/sky-day-800.webp

Rebuild after CSS/JS edits: `python3 tools/build_assets.py`.

## Testing (headless Chromium)
- Contrast scan, single-page site, 5 views at 1280 / 820 / 390 px: 0 failures.
- Server public + admin pages at 1280 / 390 px: 0 failures except the decorative poster watermark on /tickets.
- Dark Mode computed colours and font sizes, original project vs now, index (5 views), events.html, 404.html at 1280 / 390 px: 0 differences.
  Server/admin Dark Mode was not compared this way; all their new rules are scoped to `[data-theme="light"]`.
- pytest: 213 passed.

## Not covered
- The scan reads resting text only: hover, focus, error states, dropdowns, modals, tooltips and placeholders need a manual pass.
- Pages needing data (checkout, order, ticket view, most admin detail/forms) and text over photos were not scanned.
- events.html and 404.html were themed but not contrast-scanned in Light Mode.
- No Safari, Firefox or real-device testing. No visible theme switch yet.
