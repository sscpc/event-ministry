# Stage 05 — Light Mode backgrounds, cards and containers

## Changes
- Tokens (assets/css/theme-light.css): --surface-card, --surface-section, --border-card, --shadow-card, --overlay.
- White cards with blue-grey borders and soft shadows; footer uses a very light blue gradient.
- Ticket, account and admin containers, dialogs, scrims, image placeholders, events-page skeleton and photo viewer adapted.
- Every new rule is scoped to [data-theme="light"].

## Modified files
- assets/css/site.min.css
- assets/css/theme-light.css
- events.html
- index.html
- server/static/account.css
- server/static/admin.css
- server/static/ticketing.css
- docs/STAGE-05-SURFACES.md

## Testing (headless Chromium)
- Dark-surface and horizontal-overflow scan at 1280 / 820 / 390 px (site, ticketing, account and admin pages): no overflow; the only dark fills left are small status dots on /admin/finance (intentional).
- Dark Mode vs original project (colours, backgrounds, borders, shadows, font sizes), index 5 views, events.html, 404.html at 3 widths: 0 differences. Server and admin Dark Mode were not compared.
- Light text contrast scan of the single-page site: 0 failures.
- pytest: 213 passed.

## Still to check by hand
Checkout, payment, order and ticket-view pages (need a booking or gateway), admin edit forms, open dialogs, menus and photo viewer, Safari and real devices.
