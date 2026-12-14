# Stage 08 — Admin dashboard Light Mode integration

Admin Dark Mode is unchanged (verified, below). Light rules are scoped to `[data-theme="light"]` and use the existing semantic tokens.
View with `?theme=light` / `?theme=dark`. After CSS edits run `python3 tools/build_assets.py`.

## Audit result
Stages 03–07 had already adapted the admin shell, tables, forms, dialogs, tooltips, charts and the scanner. Stage 08 exercised every admin page, every role and the interactive states with seeded data, and fixed what remained:
- **Status pills** (expired, ended, redeemed, already used, invalid, refunded, paused, sales off, sent, amount mismatch, paid unfulfilled) kept their pale Dark Mode text colour on white (contrast 1.3–1.8:1). Now AA in Light. Checked by rendering all 35 pill classes and 6 finance status classes.
- **Gate scanner camera message**: when camera access is denied or unavailable, nothing was shown. `admin.js` now shows a message in the existing result box. Verification and check-in code is untouched. This also appears in Dark Mode, in that failure case only.
- **Homepage announcement label** (seen through Admin → Pages & text preview) was 2.9:1; now AA.

## Modified files
- server/static/admin.css
- server/static/admin.js
- assets/css/theme-light.css, assets/css/site.min.css (rebuilt)
- index.html (asset cache-busters only)
- docs/STAGE-08-ADMIN.md

No Python, template, database, authentication, payment, ticket, QR or finance-calculation code changed.

## Tested (headless Chromium, local server, seeded data, PayHere test credentials)
- Accounts: superadmin, administrator, gate staff, event manager, finance officer, ticketing manager, content manager, all signed in through the real login form.
- Superadmin: all ~45 admin pages in Light at 1280 and 390 px, screenshots reviewed (dashboard, events, event form, tickets, bookings, attendees, check-ins, scanner, finance overview/transactions/events/reports/new record, reports, sales, users, security, settings, content, publish, media, promos, announcements, audit, system, backups, notifications, privacy, search).
- Other roles at 1280 px in Light: every page returned the expected 200 or 403 (permissions unchanged), no unreadable text, no dark fills, no overflow.
- States: scanner valid / already-used / invalid results, camera-denied message (Light, Dark, mobile), confirmation dialog, chart tooltip, notifications, event and finance form validation errors, failed sign-in, forgot / reset / sign-up pages, mobile menu drawer.
- Automated scans per page: text contrast below 3:1, large dark fills in Light, horizontal overflow, SVG chart text (AA on dashboard, finance and reports).
- Exports respond (payments, orders CSV, report PDF).
- Dark Mode regression: computed colour, background, border, shadow, font, opacity, display, outline of every element, 108 snapshots (login, all superadmin pages, gate-staff pages, dialog, validation errors; 1280 and 390 px). Original vs changed: 0 style differences. Size-only differences exist, but the original compared with itself shows the same noise (log tables gain rows and timestamps change width between runs).
- pytest: 213 passed.

## Remaining / not tested
- Chart text is 10 px (original size); axis labels are small on phones.
- Not exercised: real email delivery, 2FA enrolment and sign-in screens, backup restore, media upload, publish-to-website output, finance document upload, privacy-request export, Excel exports.
- Real camera scanning not possible headless; only the denied path and typed-code path were tested. Safari, Firefox and real devices were not tested.
- Admin 403/404 pages use the public themed error page (existing behaviour).
- There is still no visible theme switch; Light is reached with `?theme=light`.
