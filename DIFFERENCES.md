# event-ministry: main vs combined

"combined" has everything in "main" plus the changes below. 16 new files, 18 modified, 0 removed.

## What changed
1. **Visitor accounts**: sign up, sign in, email verification, password reset, "My account", 30-day "keep me signed in".
   Database migration 9 adds `customers` and `customer_tokens` and `orders.customer_id`. Checkout is pre-filled when signed in;
   guest checkout remains. Privacy export and erasure include accounts. `/account` is excluded from indexing and caching.
   Visitor passwords need 8+ characters; staff still need 12.
2. **Earth in front of text**: `scene.js` now detects highlighted text by computed style instead of two fixed selectors.
3. **Flat visual style**: `refine.css` removes gradients, shadows, eyebrow labels and similar (single-page site only).
4. **Home page content**: new "How it all fits together" diagrams, "Sign in" link, step numbers and heading full stops removed.
5. **Custom cursor**: `cursor.js` and `cursor.css`, added to the asset build.
6. **Tests and README**: tests for accounts and the Earth effect; two new README sections.

## New files
- `assets/css/cursor.css`
- `assets/css/refine.css`
- `assets/js/cursor.js`
- `assets/js/cursor.min.js`
- `server/modules/customers.py`
- `server/routes/customer.py`
- `server/static/account.css`
- `server/static/account.js`
- `server/templates/public/_au.html`
- `server/templates/public/account.html`
- `server/templates/public/account_auth.html`
- `server/templates/public/account_forgot.html`
- `server/templates/public/account_message.html`
- `server/templates/public/account_reset.html`
- `tests/test_customers.py`
- `tests/test_earth_occlusion.py`

## Modified files
- `README.md`
- `assets/css/sections.css`
- `assets/css/site.min.css`
- `assets/js/main.js`
- `assets/js/main.min.js`
- `assets/js/scene.js`
- `assets/js/scene.min.js`
- `index.html`
- `server/__init__.py`
- `server/db.py`
- `server/modules/orders.py`
- `server/modules/privacy.py`
- `server/routes/public.py`
- `server/security.py`
- `server/seo.py`
- `server/templates/public/base.html`
- `server/templates/public/checkout.html`
- `tools/build_assets.py`

## Not included
`__pycache__` (generated, only in main) and the empty `storage/` folders (only in combined).

## Using this
- `new-files/` and `modified-files/` hold the combined versions, with their original folder paths.
- `original-versions/` holds the main versions, for comparison.
- To turn main into combined: run `git apply all-changes.patch` inside a copy of the main project folder
  (or copy `new-files/` and `modified-files/` over it).
