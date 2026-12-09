"""Draft legal pages (privacy notice, terms, refund policy, cookies).

These are plain-language DRAFTS written from what the software actually does. They are not legal advice and they make no claim of
compliance with any law. A lawyer must review them, and the business must confirm the policy choices (refunds, governing law,
entity details) before the site goes live. Entity details come from Admin -> Settings -> Legal details."""
from __future__ import annotations

LEGAL_VERSION = "2026-12-draft-1"     # recorded with every order's consent; bump when the wording changes materially

PAGES = {
    "privacy": ("Privacy notice", "/privacy"),
    "terms": ("Terms of sale and use", "/terms"),
    "refund-policy": ("Cancellation and refund policy", "/refund-policy"),
    "cookies": ("Cookies and third-party content", "/cookies"),
}


def _days(n):
    n = int(n)
    if n % 365 == 0:
        y = n // 365
        return f"{y} year{'s' if y != 1 else ''}"
    return f"{n} days"


def entity(s):
    name = s.get("legal.entity_name") or "Event Ministry [legal entity name to be confirmed]"
    addr = s.get("legal.address") or "[registered address to be confirmed]"
    mail = s.get("legal.privacy_email") or s.get("contact.email") or "[contact email to be confirmed]"
    return name, addr, mail


def page(key, cfg, s):
    """Returns (title, [(heading, [paragraph, ...]), ...])."""
    name, addr, mail = entity(s)
    if key == "privacy":
        return PAGES[key][0], [
            ("Who we are", [f"{name}, {addr}, runs this website and sells tickets to events listed on it. Questions about your personal data: {mail}."]),
            ("What we collect when you buy tickets", [
                "Your name, email address and phone number; the name (and optionally the email) of each attendee; the tickets you chose; the order and payment status; the time of your agreement to our terms.",
                "Your IP address is recorded with the order and in security logs, to detect fraud and abuse.",
                "At the gate, a scan records which ticket was checked in and when.",
                "We do not receive or store your card number, expiry date or security code. You enter card details on the payment provider's own page; we receive only the payment status and a reference."]),
            ("Why we use it", [
                "To take and confirm your order, issue and email your tickets, let you find your order again, check you in at the event, answer your questions, keep accounts, and detect and prevent fraud and misuse of the site.",
                "We do not use ticket-buyer data for marketing and we do not sell it."]),
            ("Who receives it", [
                "The payment provider (PayHere) processes your card payment. An email service sends your tickets and receipts. Our hosting and backup providers store the data on our behalf. Event staff with the right role can see order details needed to run the event. We may disclose data where the law requires."]),
            ("How long we keep it", [
                f"Unpaid or abandoned orders: {_days(cfg.retain_unpaid_days)}. Paid orders and tickets (kept for accounting and dispute purposes): {_days(cfg.retain_paid_days)}, after which buyer and attendee details are anonymised. Outgoing email copies: {_days(cfg.retain_email_days)}. Gate scan records: {_days(cfg.retain_scan_days)}.",
                "Encrypted backups are kept on a rotating schedule and expire in the same way."]),
            ("Your choices and rights", [
                f"You can ask us to give you a copy of the personal data we hold about you, correct it, delete it or stop using it, by writing to {mail}. We will check who you are before we act and tell you if we have to keep something (for example order records we must keep for accounting)."]),
            ("How we protect it", [
                "Staff sign in with strong passwords and can turn on two-step sign-in. Access is limited by role. Sensitive actions are logged. Data is stored on access-restricted servers and backed up in encrypted form. No system is perfectly secure, so we cannot guarantee absolute security."]),
            ("Cookies and third-party content", [
                "We use one essential cookie to keep your cart and order access; we use no analytics or advertising cookies. Fonts and some 3D graphics are loaded from Google Fonts and the jsDelivr network, which means your browser contacts those providers when you open the site. See the cookies page."]),
            ("Changes and contact", [f"We will update this notice when our practices change and show the date. Version: {LEGAL_VERSION}. Contact: {mail}."]),
        ]
    if key == "terms":
        return PAGES[key][0], [
            ("About these terms", [f"These terms apply when you buy tickets from {name} or use this website. By placing an order you confirm you have read them."]),
            ("Orders and payment", [
                "Prices are shown in the currency on the ticket page and include any fee shown at checkout. An order is confirmed only after we have verified the payment with the payment provider; until then your seats are held for a limited time and then released.",
                "Check the event, date, ticket type and attendee names before you pay."]),
            ("Tickets and entry", [
                "Each ticket has a unique QR code and admits one person once. Do not share or publish it: anyone who presents it first may be admitted and a second scan will be refused. Keep your ticket link private. Entry may be refused to anyone who breaks venue rules or the law."]),
            ("Changes to events", ["Organisers may change timings, line-ups or venues. If an event is cancelled or materially changed, the refund policy applies."]),
            ("Our responsibility", ["Nothing here limits rights you have by law. Subject to that, we are not responsible for losses that we could not reasonably foresee, or for events outside our control."]),
            ("Governing law and contact", [f"[Governing law and courts to be confirmed by the business and its lawyer.] Contact: {entity(s)[2]}. Version: {LEGAL_VERSION}."]),
        ]
    if key == "refund-policy":
        return PAGES[key][0], [
            ("Draft policy - the business must confirm these terms", ["The terms below are a default draft. They only apply once the business has reviewed and approved them."]),
            ("If an event is cancelled", ["You will be offered a full refund of the ticket price and fee to the original payment method, or a transfer where the organiser offers one."]),
            ("If an event is rescheduled", ["Your ticket stays valid for the new date. If you cannot attend, ask for a refund in writing within 14 days of the announcement."]),
            ("If you change your mind", ["Tickets are non-refundable once the order is confirmed, unless the organiser says otherwise on the event page."]),
            ("How refunds work", [
                f"Write to {entity(s)[2]} with your order number. Approved refunds are made through the payment provider to the original card; the time the money takes to appear depends on your bank. Refunded tickets stop working at the gate."]),
        ]
    return PAGES["cookies"][0], [
        ("Cookies we set", ["One essential, first-party cookie keeps your cart, your order access and (for staff) your signed-in session. It is not used for tracking or advertising and expires when you close the browser or after a short time."]),
        ("Cookies we do not set", ["No analytics, advertising or social-media tracking cookies."]),
        ("Third-party content", ["Your browser loads fonts from Google Fonts and a 3D library from the jsDelivr network. These providers can see your IP address and browser details when you load the page. When you pay, you are sent to the payment provider's own site, which has its own notice."]),
    ]
