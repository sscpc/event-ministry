# Stage 07 — Public website Light Mode integration

Dark Mode is unchanged (verified, see below). Every new rule is scoped to `[data-theme="light"]` and uses the existing semantic tokens.
View Light Mode with `?theme=light`; return with `?theme=dark`. Rebuild after CSS edits: `python3 tools/build_assets.py`.

## Audit result
Stages 03–06 already covered most public pages. Stage 07 audited every public page and state and fixed what remained:
- **Homepage hero**: the lower half was empty in Light (night-sky Earth is Dark-only). Added a daytime horizon (soft sky/emerald arc with atmosphere glow) behind the copy; decorative, no layout impact.
- **Primary-button arrow icons inside glass cards** (Organize an event, Book tickets, Discuss a partnership) were emerald on emerald, invisible. They now follow the button text colour.
- **Invalid form fields** (inquiry form): input border and halo turn red when the server returns a field error.
- **Layout shift on theme switch**: Light outline buttons (homepage), the CTA card, the homepage footer rule and the ticket-page footer rule added 1–2 px of border. They now draw rings/rules inside the box, so nothing moves between themes on the ticket pages, inquiry, events and the homepage (the homepage footer keeps its Stage 05 inset, 14 px horizontally).

## Modified files
- assets/css/theme-light.css (source), assets/css/site.min.css (rebuilt)
- server/static/ticketing.css
- index.html (asset cache-buster only)
- docs/STAGE-07-PUBLIC-SITE.md

No JavaScript, template, or payment code changed (PayHere/Stripe untouched).

## Tested (headless Chromium, local server, PayHere test credentials, gateway request stubbed)
- Light screenshots reviewed at 1280 px: homepage and its four tabs, footer, /tickets, event page, ticket selection, checkout (empty, filled, validation errors), payment redirect, order pending / paid / failed, ticket check, order lookup, sign-in, sign-up, forgot password, inquiry (+ errors), terms, privacy, refunds, cookies, 404, events.html (loading, list, no match, detail, load error with sample data injected in the browser).
- 820 px and 390 px: contrast scan on 10 pages and no horizontal overflow on 10 pages. Mobile booking flow reached the payment redirect; mobile checkout form visible and usable.
- Contrast scan (text below 3:1) at 1280/820/390: 0 findings on server pages; the only hits are the homepage sample-ticket SVG text, which uses SVG fill and is a scanner false positive.
- Real booking flow in the browser: quantity buttons, validation, form fill, submit to the PayHere hand-off. Paid and failed orders created through the signed-webhook route.
- Dark Mode vs the original project: computed colour, background, border, shadow, font, opacity, display and box size of every element, 18 pages at 1280 and 390 px: 0 differences. (A looping cursor-glow animation was excluded; it behaves identically in both builds and its CSS/JS files are byte-identical.)
- Theme switch Dark→Light with no reload: 0 moved elements on /tickets, event page, /inquiry, events.html.
- pytest: 213 passed.

## Remaining / not tested
- Admin pages were not re-checked in this stage (not public).
- Not exercised: real PayHere/Stripe hosted pages and webhooks from a live account, email links, ticket PDF contents, QR camera scanning, account dashboard when signed in, maintenance page, error pages other than 404.
- Dark Mode hover/focus/error states were not compared (new rules are Light-only).
- Pages were tested with a seeded sample event; real posters and long event names were not.
- Safari, Firefox and real devices not tested. No visible theme switch yet (Light is reached with ?theme=light).
- Known browser notice: "ViewTransition opt-in disabled" when a tab change interrupts a view transition.
