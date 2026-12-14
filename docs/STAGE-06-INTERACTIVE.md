# Stage 06 — Light Mode buttons, icons and interactive components

## Modified files
- assets/css/site.min.css
- assets/css/theme-light.css
- index.html
- server/static/account.css
- server/static/admin.css
- server/static/ticketing.css
- docs/STAGE-06-INTERACTIVE.md

## Changes
State tokens in theme-light.css; hover, active, focus, selected, disabled, loading, error and success styling for buttons, forms, menus, dialogs, scanner results and alerts.
Fixed: dark mobile menu, near-invisible disabled buttons, invisible admin logo, custom cursor covering menu text.
The white logo artwork shows as black in Light Mode (same as the public header). No JavaScript was changed.

## Tested (headless Chromium)
- Hover and keyboard focus on 325 controls (site, ticket selection, checkout, sign-in, order lookup, six admin pages): no text contrast failures or missing focus indicators.
- Mobile menu opens and closes with Escape; mega menu opens; admin dialog displays; booking flow reaches checkout.
- Dark Mode at rest vs original (index, events, 404; 3 widths): see reply. pytest: 213 passed.

## Remaining / not tested
- Payment gateway hand-off, order confirmation, ticket view with QR, camera scanning and file uploads were not exercised.
- Loading, error and success states are styled but were not all triggered.
- Dark Mode hover/focus states, and server/admin Dark Mode, were not compared (new rules are Light-only).
- One browser notice during testing: "ViewTransition opt-in disabled".
- Safari, Firefox and real devices not tested. No visible theme switch yet.
