# Event Ministry - security, privacy and system protection (Stage 11)

This document describes what the software does, what was found and fixed, what is still open, and what you must do at deployment. It makes no claim that the site is "secure" or "compliant" with any law: it records controls and test results.

## 1. Controls in place

**Sign-in and sessions** - scrypt password hashes; 12+ character policy with mixed case, a digit, common-password and own-email checks; generic "incorrect email or password" for every failure; account lock after 5 failures for 15 minutes; per-IP rate limits; fresh session on sign-in (no fixation); session ends after `EM_ADMIN_IDLE_MINUTES` of inactivity (default 30) and when the password changes; sign-out clears the session; optional authenticator-app (TOTP) two-step sign-in with single-use codes, attempt limits and an encrypted secret; `EM_REQUIRE_2FA=1` forces it for Super administrators and Administrators; password reset by single-use, expiring, hashed token; safe `next=` redirects.

**Authorisation** - 7 roles with explicit permissions checked on the server for every admin route (route enumeration test proves all of them refuse anonymous users, and every POST needs a CSRF token); money, exports, backups, security log and privacy tools restricted by role; user management safeguards (no self-escalation, last Super administrator protected).

**Application** - CSRF token on every state-changing request; Jinja auto-escaping everywhere; parameterised SQL only (the few dynamic fragments are fixed strings or whitelisted columns); strict CSP (`script-src 'self'`) on admin, ticketing and legal pages; hash-based CSP on the marketing pages (inline snippets allowed by SHA-256 only); HSTS, `X-Content-Type-Options`, `X-Frame-Options: DENY`, Referrer-Policy, Permissions-Policy, COOP/CORP; `no-store` and `noindex` on private pages; Host-header allow-list; rate limits on login, checkout, lookup, order views, 2FA; generic error pages with a reference number (no stack traces, paths or SQL); `__Host-` session cookie over HTTPS; Secure/HttpOnly/SameSite=Lax cookies.

**Payments and tickets** - merchant secret only in server environment variables, never in pages or JS (tested); PayHere `md5sig` verified with constant-time comparison; amount, currency and merchant checked against the stored order; replayed or conflicting notifications cannot issue a second set of tickets (idempotent event keys inside one transaction); browser return from the gateway is never proof of payment; no card data is received or stored (tested against a database dump); tickets are issued only after verified payment; unique ticket numbers and HMAC-signed QR tokens; QR payload carries no personal data; the database is the source of truth at the gate; check-in is atomic so a ticket admits once; order, PDF, ZIP and QR files need the per-order secret link or a session grant; refunded/void tickets stop working.

**Data and privacy** - only the fields needed to sell and admit are collected (name, email, phone, attendee names; attendee email optional); no personal data in URLs or the QR code; role-restricted CSV exports that neutralise spreadsheet formulas; subject-access export and erase (anonymise) tools with an audit trail that stores only a hash of the address; configurable retention job; consent checkbox with timestamp and wording version stored on each order; logs and audit details exclude passwords, secrets and card data (tested).

**Files** - uploads checked for extension, real content type (Pillow/magic bytes), size and pixel count, re-encoded, stored under random names outside the web root; extension/content mismatches refused; no SVG/HTML/PHP/executables; path traversal in names and URLs refused (tested); private data (database, key, backups, PDFs) is not served by any route and files are mode 0600/0700.

**Backups** - see `docs/BACKUP_AND_RECOVERY.md`: encrypted, verified on creation, rotated, restore never overwrites live data.

**Monitoring** - append-only audit log (database triggers block edits and deletes); searchable Security page (sign-ins, accounts, payments, requests, data, backups); recorded events include logins, failures, lock-outs, 2FA failures, session expiry, CSRF failures, permission denials, rate limiting, rejected payment notifications, role changes, backups, privacy actions; admin notifications for lock-outs and bursts of rejected payment notifications; dashboard alerts for a stale backup, missing 2FA and many failed sign-ins; posture checklist (`security-check` CLI exits non-zero when something is red).

## 2. Vulnerability register

| # | Finding | Severity | Status |
|---|---|---|---|
| 1 | No inactivity timeout for staff sessions | Medium | Fixed |
| 2 | Password rules allowed weak and common passwords | Medium | Fixed (policy + denylist + leet-speak check) |
| 3 | No second factor for privileged accounts | Medium | Fixed (optional, enforceable) |
| 4 | Failed sign-ins, rate limiting, CSRF failures, permission denials and forged payment notifications were not recorded or alerted | Medium | Fixed |
| 5 | No backup, verification or restore tooling | High (availability) | Fixed |
| 6 | No retention policy or personal-data request tooling | Medium (privacy) | Fixed |
| 7 | No privacy notice, terms, refund policy, cookie statement or recorded consent | High (legal readiness) | Drafts + consent record added; **lawyer review required** |
| 8 | Marketing pages had no Content-Security-Policy | Medium | Fixed (hash-based CSP, verified in a browser) |
| 9 | Missing HSTS, Permissions-Policy, COOP/CORP | Low | Fixed |
| 10 | Unexpected exceptions could surface the framework error page | Medium (info disclosure) | Fixed (generic page + reference id) |
| 11 | No Host-header validation | Low-Medium | Fixed (allow-list; must be configured) |
| 12 | Session cookie not host-locked | Low | Fixed over HTTPS (`__Host-` prefix) |
| 13 | Database/instance files used default permissions | Low-Medium | Fixed (0700/0600 at start-up, `secure_delete`, `trusted_schema=OFF`) |
| 14 | Two backups in the same second overwrote each other (found by new tests) | Low | Fixed |
| 15 | Image upload accepted a file whose extension did not match its real type (found by new tests) | Low | Fixed |
| 16 | Password policy accepted `Qwerty123456!` (found by new tests) | Low | Fixed |

## 3. Remaining risks (not fixed, or only reduced)

1. **Legal text is draft.** A lawyer must review the privacy notice, terms, refund policy and the retention periods, and the business must fill in legal entity details (Admin -> Settings -> Legal details) and decide the refund policy.
2. **Rate limiter is in memory** and per process. With several workers or servers it is weaker. Run one worker, or add rate limiting at the reverse proxy/CDN as well.
3. **No WAF / DDoS protection.** Put the site behind a CDN or proxy with these features.
4. **Order link token in the URL (`?t=`)** can end up in browser history, email-provider scans or proxy logs. Mitigated by 192-bit random tokens, `no-referrer`, `no-store`, `noindex`, and rotation on erasure; not removed because it keeps the emailed link working in every mail client.
5. **Third-party scripts without Subresource Integrity:** the 3D library is loaded from jsDelivr and fonts from Google. A compromise of those providers would affect visitors. Self-host both before launch if this matters to you.
6. **Audit log keeps IP addresses indefinitely** (it is append-only by design). Decide on a policy (for example archive and truncate by a controlled maintenance procedure) with your lawyer.
7. **Account lock-out can be abused** to lock a known staff address for 15 minutes. The trade-off was accepted; super administrators can unlock.
8. **2FA recovery** depends on a Super administrator resetting it. Keep two Super administrator accounts.
9. **Single server, SQLite.** No automatic fail-over. Backups must be copied off the server (not automatic).
10. **Dev server banner:** `flask run` shows a Werkzeug `Server` header. Run behind gunicorn/waitress and a proxy that removes it.
11. **Untested here:** live PayHere sandbox/production, real SMTP, TLS/HSTS on a real domain, other browsers than Chromium, a third-party penetration test, load/denial-of-service behaviour.
12. **Backups on the same disk** protect against mistakes, not against loss of the server, until the off-site copy is set up.

## 4. Deployment checklist

1. Serve only over HTTPS with `EM_BASE_URL=https://...`; set `EM_TRUST_PROXY=1` only behind your own proxy.
2. Set `EM_ALLOWED_HOSTS`, `EM_REQUIRE_2FA=1`, `EM_BACKUP_PASSPHRASE`, `EM_BACKUP_DIR` (separate disk) and the PayHere variables (`EM_PAYHERE_SANDBOX=0` only when live). Keep `.env` out of Git (`.gitignore` does this); permissions 600.
3. Install the cron jobs in `docs/BACKUP_AND_RECOVERY.md`; configure the off-site copy; do a restore drill.
4. Run `flask --app server:create_app security-check` and clear every red/yellow line you can.
5. Create named accounts (no shared logins), turn on two-step sign-in for each administrator.
6. Use a PayHere sandbox test purchase end to end; confirm the notify URL is reachable and the signature check passes.
7. Fill in legal details and have the legal pages reviewed.

## 5. Sri Lankan data-protection readiness (not legal advice)

The Personal Data Protection Act, No. 9 of 2022 is being brought into force in stages. According to reporting on Extraordinary Gazette No. 2498/16 (22 July 2026), section 2, section 3, Part I and Part III start on **1 January 2027** (Part III covers controller and processor obligations such as breach notification, data protection officers, impact assessments, processor contracts and cross-border transfers). The sources found did not say when the data-subject-rights and enforcement parts start. Check the Data Protection Authority (dpa.gov.lk) and a lawyer for the current position and for whether and how the Act applies to the business.

What the software already supports for that kind of regime: a published privacy notice, consent record, data minimisation, retention limits, subject export and erasure tools, access control, audit logs and breach-investigation evidence. What the business still has to do: decide its legal role and basis for processing, write processor contracts (PayHere, email and hosting providers), decide whether a data protection officer is needed, prepare a breach-notification procedure, and confirm retention periods and the 30-day internal response target for personal-data requests.

## 6. Security test report

All tests run against a throw-away database with controlled test accounts and signed test payment notifications; no real customer data or live gateway was used.

- **Automated:** 131 tests, all passing (70 from earlier stages plus 61 new security tests in `tests/test_security.py`). Run: `python3 -m pytest -q`.
- **Coverage by area:** unauthorised access to every admin GET route; CSRF on every admin POST route and the public forms; role matrix and privilege escalation; SQL-injection payloads on every admin list and public input (data and schema intact, no hashes in output); stored and reflected XSS in attendee, buyer and query text; hostile uploads (PHP, SVG with script, HTML, EXE, polyglot, oversized, traversal names, mismatched extensions); exposed paths (`.env`, key file, source, database, storage, backups, encoded traversals); secrets absent from pages, JSON and JavaScript; ticket, PDF, ZIP and QR files without the order link; payment tampering (bad signature, wrong merchant, currency, amount, replay, duplicate payment id); duplicate ticket and QR uniqueness; tampered QR tokens; double check-in; lock-out, enumeration, rate limits, session fixation, idle expiry, password change, open redirects; 2FA flow, code replay, brute force and enforcement; backup/restore/encryption/tamper/zip-slip/prune; privacy export, erase, retention and consent; log content; CSP hash matching, headers, cookie flags, HTTPS mode; error pages without leaks; Host allow-list; legal pages without compliance claims.
- **Browser (Chromium only):** 9 public/login pages at phone and desktop size, 13 admin pages and the new security pages on a phone: no console errors, no CSP violations, no horizontal overflow; the 3D scene and fonts load under the new CSP (the sandbox could not reach the CDN, so the built-in fallback planet was used there - test once with real network).
- **Command-line drill:** backup -> verify -> restore -> integrity check passed; wrong passphrase refused; restore into a non-empty folder refused; `security-check` runs.
- **Defects found by the tests and fixed:** items 14, 15 and 16 above.
- **Not covered:** OWASP categories that depend on the deployment (TLS configuration, proxy headers, logging infrastructure, dependency CVE scanning - `pip-audit` could not be installed offline: run it before launch), third-party penetration test.

## 7. OWASP Top 10 (2021) mapping

A01 Broken access control - role checks, route enumeration test, order-link checks. A02 Cryptographic failures - scrypt, HMAC tokens, Fernet-encrypted TOTP secrets and backups, HTTPS/HSTS, no card data. A03 Injection - parameterised SQL, auto-escaping, CSP, fuzz tests. A04 Insecure design - idempotent payments, server-side price/stock checks, atomic check-in. A05 Security misconfiguration - headers, Host allow-list, posture checklist, file modes. A06 Vulnerable components - small dependency set; run `pip-audit` before launch (not done here). A07 Authentication failures - policy, lock-out, 2FA, session rules. A08 Integrity failures - verified payments, signed QR tokens, verified backups; CDN scripts without SRI (remaining risk 5). A09 Logging and monitoring - security log, alerts. A10 SSRF - the app makes no user-directed outbound requests.

## Finance data (Stage 12)
Finance pages need the finance.* permissions, are never cached, and are not reachable from the public site. Gateway-sourced rows are locked by database triggers, confirmed records cannot be deleted, receipts are validated by content, stored outside the web root and served as attachments. Money fields are validated as positive amounts with two decimals.
