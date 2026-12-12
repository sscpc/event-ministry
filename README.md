# Event Ministry — Stage 07: Ticket booking & management

Stage 06 website (static, unchanged apart from two footer links and the tabbed navigation) **plus** a Python/Flask
ticketing platform that serves it. The Stage 06 project had no backend or database, so there was no existing
framework to extend; this stage adds Flask + SQLite (plain portable SQL; moving to PostgreSQL means replacing `server/db.py`).

## Run it
```
pip install -r requirements.txt
cp .env.example .env                       # fill in later; works without payment credentials (checkout stays disabled)
python3 -m flask --app server create-admin # first administrator (there is no default account)
python3 -m flask --app server seed-demo    # OPTIONAL: one clearly labelled SAMPLE event (never in production)
python3 -m server                          # http://127.0.0.1:5000   (production: gunicorn 'server:create_app()' behind HTTPS)
python3 tests/test_ticketing.py            # 16 end-to-end tests
```
Public: `/tickets`, `/orders/lookup`. Admin: `/admin`. Webhook URL to give the gateway: `https://<domain>/webhooks/payhere` (or `/stripe`).

## Modules (`server/modules/`)
| Spec | Module |
|---|---|
| Event ticket configuration | `ticket_config.py` (+ admin `events/…`) |
| Ticket selection / pricing | `selection.py` — server recomputes prices, limits, windows, fees |
| Checkout | `routes/public.py` + `orders.create_order` (stock re-checked under write lock, 15-min reservation, idempotency key) |
| Payment processing | `payment_service.py` + `payments/` (gateway interface; PayHere + Stripe adapters) |
| Order management | `orders.py` (orders, items, attendees, payments, tickets are separate tables) |
| PDF generation | `pdfgen.py` |
| QR codes | `qrcodes.py` |
| Email delivery | `emailer.py` (outbox + SMTP) |
| Ticket verification | `verification.py` + `/admin/scan` |
| Administration | `routes/admin.py`, roles in `security.py` |

## Payment rules as implemented
* Customers pay on the gateway's hosted page; no card data touches this server or the DB.
* **Tickets are created in exactly one place** (`payment_service._apply`), only after a signed webhook (or server-to-server verification) whose amount and currency equal the order. The browser returning from the gateway proves nothing.
* Replayed webhooks are ignored; a second payment for a paid order is flagged; amount mismatches create no tickets.
* Payment arriving after the reservation lapsed and stock is gone → `paid_unfulfilled` (admin alert, refund by hand), never oversold.
* With no gateway configured, checkout refuses orders. There is no fake/dev "success" path.

## Ticket numbers & QR
`EM-[2 letters]-[YYMMDD]-[0001…]`, allocated server-side inside a write transaction from a counter per (code, date) owned by one event; `UNIQUE` on the number. Two events cannot share the same code + date (rejected at save). QR = `https://<domain>/v/<random token>` (128-bit random + HMAC); no personal data. Redemption is one atomic `UPDATE … WHERE status='valid'`; every scan is logged.

## Roles
superadmin (everything, users) · admin (events, tickets, orders, exports, scan, audit) · finance (read + exports + audit) · gate (scanner only).

## Waiting on you (needed at the end)
1. **Gateway + credentials.** Pick PayHere or Stripe (or another: add `server/payments/<name>.py`). Both adapters are written from the providers' documented signing schemes and unit-tested with test secrets, but **have not been run against a live/sandbox account** — do a sandbox purchase before launch.
2. **SMTP details** and a sending domain (SPF/DKIM). Until then confirmation emails stay queued.
3. HTTPS domain for `EM_BASE_URL` (QR codes embed it, so choose it before printing tickets).
4. Event posters (upload in admin) and real events/prices.

## Known limits
* Rate limiting is in-process memory (fine for one worker; use Redis for several).
* Refunds are recorded, not executed: refund in the provider dashboard, then "Mark refunded" (voids tickets).
* Free (0-price) tickets are not supported; prices must be > 0.
* PDF font is DejaVu Sans (Latin/Cyrillic/Greek…). Sinhala/Tamil attendee names need a Noto font added in `pdfgen.py`.
* Camera scanning uses the browser's BarcodeDetector (Chrome/Android); handheld scanners and manual entry work everywhere.

---
# Stage 08 — Responsive design & mobile optimisation

## What changed
* `assets/css/responsive.css` (loaded last): safe-area insets (notches), `100dvh`, 44px touch targets on touch devices, mobile menu sheet (scrim, staggered links, scroll-safe), landscape-phone rules, large-screen scaling, legibility shadows over the 3D Earth on small screens.
* Ticketing: stacked event/ticket/checkout/attendee layouts on phones, **sticky checkout bar** on the ticket picker, 16px inputs (no iOS zoom), confirmation page with **Show QR** + **Download PDF** per ticket and a full-width **ZIP** button, new on-screen ticket page `/orders/<id>/qr/<ticket>` (large server-rendered SVG QR, prev/next, keeps the screen awake while open). Admin pages: scrollable nav, bigger controls on phones.
* Performance: minified bundles (`site.min.css`, `*.min.js`) with `?v=` cache-busting, immutable caching + gzip for assets, poster `srcset` (640/1200 px variants written on upload) with width/height to avoid layout shift, hidden-canvas starfield no longer burns CPU, `Save-Data`/2g connections skip the Three.js download (CSS horizon fallback shows instead).
* Animation: all existing effects kept. Reduced-motion, low-power tiering, WebGL-unavailable and context-lost fallbacks were already present and re-verified.

## Build step (after editing any CSS/JS under `assets/`)
    python3 tools/build_assets.py      # needs esbuild; rewrites the ?v= hashes in index.html
Source files stay in place; the page loads the `.min` bundles.

## Testing done (see summary delivered with this stage)
Chromium (Playwright) at 1920, 1366, 1024, 820, 1180, 412, 390, 360, 320 px across 13 public + 7 admin pages: 189 checks, 0 horizontal overflow, 0 JS errors. `python -m pytest tests` → 19 pass.

## Not verified (be aware)
* Only Chromium was available: **no real iPhone/Android hardware, no Safari/WebKit or Firefox runs.** Test on real devices before launch.
* The sandbox blocks CDNs/Google Fonts, so the Three.js GLB path and web fonts were not exercised; the procedural/2D fallbacks were.
* The site contains no background videos; nothing to optimise there.
* Enable brotli/gzip and HTTP/2 at your reverse proxy for best mobile speeds (in-app gzip covers assets only).

---
# Stage 09 — SEO, performance & search-engine readiness

## What is implemented
* **Real URLs for every tab:** `/`, `/about`, `/events`, `/services`, `/contact` (+ `/tickets`, `/tickets/<slug>`). Each has its own `<title>`, meta description, canonical, Open Graph and Twitter tags, rendered by `server/seo.py`. The active tab is rendered on the server (others get `hidden`), so there is no flash of the wrong tab and it works without JavaScript. Old `/#about` links still work; `/index.html` and `/about/` 301 to the canonical URL. In-page tab switching updates the URL, title, description and canonical.
* **Headings:** exactly one `<h1>` per URL (hero on `/`, the tab's first heading elsewhere); no skipped levels.
* **robots.txt** and **sitemap.xml** are generated (`/robots.txt`, `/sitemap.xml`). The sitemap lists the 5 marketing URLs, `/tickets` and every *published, non-hidden* event (with its poster as an image entry). Drafts and events ticked "Hide from search engines" are excluded.
* **Private pages:** `/admin`, `/orders`, `/v/`, `/webhooks`, and the select/checkout steps send `X-Robots-Tag: noindex, nofollow` and are disallowed in robots.txt. Internal preview pages (`events.html`, `design-system.html`) are noindex. Error pages are noindex.
* **Structured data (JSON-LD), all built from site copy / the database:**
  Organization + WebSite on `/`; BreadcrumbList on every other page; ItemList on `/tickets`; **Event** on each event page (name, start date with +05:30 offset, venue + address, organizer, poster, description, and an Offer per ticket category with the real price/currency and InStock / PreSale / SoldOut). Past events carry no offers. An event whose venue is empty or "to be announced" gets **no** Event markup (Google requires a real location, and we do not invent one).
* **Per-event SEO controls:** description comes from the event description (or a plain generated sentence from the name/date/venue); admin has a new **"Hide from search engines"** checkbox (migration 2 adds `events.seo_noindex`).
* **Social previews:** `og:*` + `twitter:summary_large_image` on every public page. Events use their poster (1200 px variant, with width/height); everything else uses the branded `assets/img/og-default.jpg` (1200×630, 43 KB, well under WhatsApp's 300 KB guidance).
* **Performance:** marketing pages, sitemap and robots no longer set a cookie (cacheable by a CDN); HTML has an ETag (304 on revalidation) and gzip; Google Fonts CSS no longer blocks first paint; poster uploads also write WebP variants served through `<picture>` (about 50% smaller on photographic art in my test); photo slots with no file yet render the branded frame instead of requesting a 404; `tools/optimize_images.py` makes 480/960/1600 px WebP+JPEG variants of the client photos, and the pages use them automatically.
* **Tools:** `python3 tools/seo_audit.py http://127.0.0.1:5000` crawls the sitemap and reports titles, descriptions, canonicals, h1s, alt text, OG tags, JSON-LD completeness, broken links/assets and noindex headers.

## Before launch (required)
1. Set **`EM_BASE_URL=https://your-real-domain`**. Canonicals, the sitemap, Open Graph URLs, JSON-LD and the `Sitemap:` line all use it. Until then they point at `http://localhost:5000`.
2. Upload real photos to `assets/img/photos/` (names in README.txt), run `python3 tools/optimize_images.py`, then **update the `alt` text in index.html** to describe the real picture.
3. Enter real events in admin (real venue + address, description, poster). Tick "Hide from search engines" on any test/sample event.

## Connecting Google Search Console
1. Go to search.google.com/search-console → *Add property*. Choose **Domain** (DNS TXT record at your registrar) or **URL prefix** (`https://your-domain/`).
2. URL-prefix + "HTML tag" method: copy the `content` value of the `<meta name="google-site-verification">` tag it shows, put it in your environment as `EM_GOOGLE_SITE_VERIFICATION=<value>`, restart the app, check the home page source contains the tag, then click **Verify**.
3. *Sitemaps* → enter `sitemap.xml` → Submit. Status should read "Success".
4. Use *URL inspection* on `/`, `/about` and one event page → **Request indexing**. Check *Pages* and *Enhancements* (Breadcrumbs, Events) after a few days.
5. Test an event page in search.google.com/test/rich-results.

## Connecting Bing Webmaster Tools
1. bing.com/webmasters → *Add site* (or **Import from Google Search Console** after the steps above — quickest).
2. For manual verification choose the "HTML Meta Tag" method, copy the `content` of `<meta name="msvalidate.01">`, set `EM_BING_SITE_VERIFICATION=<value>`, restart, click **Verify**.
3. *Sitemaps* → submit `https://your-domain/sitemap.xml`.

## What was and was not tested (honest status)
* Run here: `pytest` (26 pass), `tools/seo_audit.py` (9 sitemap URLs, 22 links/assets, 0 problems), headless-Chromium timing at mobile and desktop sizes, tab navigation/back button/mobile menu, 40 page loads with no overflow or JS errors.
* **Not run (not possible from this environment):** Google PageSpeed Insights, Lighthouse, Rich Results Test, Search Console, Bing Webmaster Tools — they need a public https URL. Structured data was checked against the required properties by my own script, **not** validated by Google. Core Web Vitals field data does not exist until real visitors use the live site.
* Nothing here means the site is indexed or ranks: that depends on Google/Bing crawling it after launch.

## Known SEO limits
* Each URL's HTML still contains the other tabs' sections (marked `hidden`), so crawlers may see the same text on several URLs. Trimming them per URL would need the tabs to load content on demand.
* Google Fonts and the Three.js library are third-party (fonts.googleapis.com, cdn.jsdelivr.net). Self-hosting both is the next performance step; they could not be downloaded here.
* No real contact details or social profiles exist yet, so Organization has no `contactPoint`/`sameAs`. The homepage "Our Events" cards are labelled samples and are deliberately **not** marked up as events.
* The DB has no end time or performer, so Event markup has no `endDate`/`performer`.
* Enable brotli/HTTP2 and consider a CDN in front for best Core Web Vitals.

---

# Stage 10 - Admin dashboard & website CMS

One dashboard at `/admin/` (the existing admin, extended - no second dashboard). Sign in, then everything is in the sidebar; items you may not use are hidden and the server refuses them anyway (HTTP 403).

## Roles
| Role | Can |
|---|---|
| Super administrator | everything, incl. administrators and roles |
| Administrator | events, tickets, bookings, refunds, payments, content, media, settings, reports, activity log, create/manage **event staff** |
| Event manager | create/edit/publish events, media, view tickets/reports |
| Ticketing manager | ticket categories/prices, bookings, refunds, payments, scanning, reports |
| Finance (read-only) | bookings, payments, reports, exports, activity log |
| Content manager | website text, announcements, promotions, media |
| Verification staff | gate scanner + check-in records only |

Administrators can never create, edit, deactivate or reset a super administrator or another administrator; nobody can change their own role or deactivate themselves; the last active super administrator cannot be deactivated.

## Database (migration 3, automatic, keeps all data)
`users` rebuilt with the wider role list; `events` + `cover_media_id`, `featured`, `category_id`; new tables `event_categories`, `media`, `event_gallery`, `site_settings`, `site_content`, `announcements`, `promos`, `notifications`, `password_resets`, `refunds`. Back up `instance/ticketing.db` before upgrading.

## How things work
- **Website text**: Admin > Pages & text. Edits are drafts; *Preview draft* shows them; *Publish* makes them live. Text is escaped (no HTML). Clearing a field restores the original wording.
- **Refunds**: the app never moves money. Refund in the payment provider's dashboard, then record it on the order. Full = voids unused tickets; partial = amount recorded, tickets stay valid. Verified revenue = paid orders minus partial refunds; fully refunded orders are excluded.
- **Password reset**: one-time link, 1 hour, stored hashed; emailed if SMTP is set, otherwise shown once to the super administrator/administrator.
- **Maintenance mode** (Settings > Site status): visitors get a 503 "back soon" page; admin, signed-in staff, payment webhooks, order pages and ticket checks keep working.
- **Media**: images re-encoded, resized, WebP variants made; videos MP4/WebM validated by signature; SVG and anything else rejected; deleting is blocked while an item is in use.
- No visitor/page-view analytics are collected (no tracking scripts). Reports cover events, bookings, tickets, revenue and check-ins.

## Stage 11 - security, privacy and backups

Read `SECURITY.md` (controls, vulnerability register, remaining risks, deployment checklist) and `docs/BACKUP_AND_RECOVERY.md`.

New settings (all optional, see `.env.example`): `EM_ADMIN_IDLE_MINUTES`, `EM_REQUIRE_2FA`, `EM_ALLOWED_HOSTS`, `EM_PUBLIC_CSP`, `EM_BACKUP_DIR`, `EM_BACKUP_PASSPHRASE`, `EM_BACKUP_KEEP_*`, `EM_RETAIN_*`.

Commands (`flask --app server:create_app ...`):

| Command | Purpose |
|---|---|
| `backup [--prune]` | make, verify and record a backup (encrypted when `EM_BACKUP_PASSPHRASE` is set) |
| `backup-verify FILE` | prove a backup can be restored |
| `restore-backup FILE --to DIR` | unpack into an empty folder (never overwrites live data) |
| `apply-retention [--dry-run]` | anonymise old unpaid/paid orders and purge old emails, scans, resets |
| `security-check` | print the posture checklist; exit 1 if anything is red |

New admin pages: Security (log + posture), Privacy & data (requests, export, erase, retention), Backups (Super administrator only), Two-step sign-in (My account). Public pages: `/privacy`, `/terms`, `/refund-policy`, `/cookies` are **drafts** until a lawyer reviews them; fill in Admin -> Settings -> Legal details.

Tests: `python3 -m pytest -q` (131 tests including `tests/test_security.py`).

## Stage 12 - finance

Admin > Finance: revenue, expenses, refunds, transactions, event-wise statements and reports (PDF, XLSX, CSV). Ticket payments and order refunds are recorded automatically and cannot be edited; manual entries are labelled and can need verification by a Finance officer. Migration 5 adds the tables automatically. Full details: `docs/FINANCE.md`.

## Still needed from you at the end
Payment gateway keys, SMTP, https domain, real events/photos (see "Before launch").
Also before launch: a lawyer's review of the legal pages and your legal entity details; `EM_BACKUP_PASSPHRASE`, an off-site backup copy and a restore drill; `EM_ALLOWED_HOSTS`, `EM_REQUIRE_2FA=1`; `pip-audit` on the dependencies.


---

## Stage 7 - final QA (SEO, performance, responsiveness, functional)

Read this section first when reviewing; the full report was delivered with this stage.

**Changed in this pass**
* `server/routes/admin_finance.py` was **missing from the delivered archive** (admin.py imports it, so the app could not start). It has been **rebuilt** from the finance templates, `modules/finance*.py`, `docs/FINANCE.md` and `tests/test_finance.py` (all 33 finance tests pass). If you have the original file in your repository, keep the original and discard this one.
* `server/routes/admin_orders.py`: recording an order refund now syncs the finance ledger immediately (`docs/FINANCE.md` already said it should).
* Event pages: very long event names no longer produce a title over 70 characters (`<title>` and `og:title` stay in step).
* `assets/css/responsive.css`: soft text halos no longer push the page 26-66 px wider than the screen on phones/tablets (mobile browsers were zooming out).
* `assets/js/main.js`: Home keeps a level-1 heading after switching tabs from a deep link. `assets/js/scene.js`: the optional Earth colour map is requested only when `<html data-earth-map>` is set (it was a 404 on every page view). Bundles rebuilt with `python3 tools/build_assets.py`.
* `server/static/ticketing.css`: 16 px form controls on phones (no iOS zoom), larger footer tap targets.
* `pytest.ini` added (the archive contains superseded copies under `files/` and `server/server/` that broke plain `pytest`); `tests/test_stage7_qa.py` added.

**Housekeeping you may want to do:** `files/`, `server/server/`, `archive/` and `server/__pycache__/` are superseded or generated and are not used by the app; they were left untouched.

Run: `python3 -m pytest -q` (196 tests), `python3 tools/seo_audit.py http://127.0.0.1:5000`.


## Earth in front of highlighted text
`assets/js/scene.js` (`Occlude`) finds every gradient-filled, outlined or see-through-fill word by computed style and masks the part inside the Earth's silhouette each frame. Ordinary solid-colour text is never touched. Opt out one element with `data-earth-ignore`, force one in with `data-earth-behind`. Run `python3 tools/build_assets.py` after editing.


## Flat style and diagrams
`assets/css/refine.css` applies the clean-design checklist to the single-page site (scoped to `html.js-tabs`): no gradients, shadows, borders, dividers, pills, eyebrow labels, all-caps, numbered steps or headline full stops. It also holds the diagram styles, and each part of the page gets its own simple visual instead of one repeated chart: big editorial type (home steps), a notched ticket strip (how it works), a rising staircase (our process), two lanes (`.lanes`, who does what), a countdown ring (`.hold`), a progress bar (`.life`) and a two-outcome split (`.gate`). They live in the `#flows` section. Highlighted words are solid brand colour and carry `data-earth-behind`, so the Earth effect still applies. To undo the flat style, remove `"refine"` from `CSS` in `tools/build_assets.py` and rebuild.
