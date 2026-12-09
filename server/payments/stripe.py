"""Stripe Checkout adapter (hosted payment page; Visa / Mastercard where enabled on the Stripe account).

* Session is created server-side; the browser is redirected to Stripe's page.
* Webhooks are authenticated with the Stripe-Signature header (HMAC-SHA256 over "<t>.<body>", 5 min tolerance).
* verify() re-reads the Checkout Session from Stripe's API (server-side verification).

NOT yet exercised against a live Stripe account - needs the client's keys (see README). Signature handling is unit-tested.
"""
import hashlib
import hmac
import json
import time
import urllib.parse
import urllib.request

from .base import Gateway, GatewayError, GatewayEvent, StartResult

API = "https://api.stripe.com/v1"


class Stripe(Gateway):
    name = "stripe"
    label = "Stripe"

    def configured(self, cfg):
        return bool(cfg.stripe_secret_key and cfg.stripe_webhook_secret)

    def _call(self, cfg, method, path, data=None, idem=None):
        headers = {"Authorization": "Bearer " + cfg.stripe_secret_key}
        body = None
        if data is not None:
            body = urllib.parse.urlencode(data).encode()
            headers["Content-Type"] = "application/x-www-form-urlencoded"
        if idem:
            headers["Idempotency-Key"] = idem
        req = urllib.request.Request(API + path, data=body, headers=headers, method=method)
        try:
            return json.load(urllib.request.urlopen(req, timeout=15))
        except Exception as e:                       # network / API error
            raise GatewayError(f"Stripe request failed: {type(e).__name__}") from e

    def start(self, cfg, order, payment, event, urls):
        if not self.configured(cfg):
            raise GatewayError("Stripe is not configured.")
        data = {
            "mode": "payment", "success_url": urls["return"], "cancel_url": urls["cancel"],
            "client_reference_id": payment["gateway_ref"], "customer_email": order["buyer_email"],
            "line_items[0][quantity]": "1", "line_items[0][price_data][currency]": payment["currency"].lower(),
            "line_items[0][price_data][unit_amount]": str(payment["amount_minor"]),
            "line_items[0][price_data][product_data][name]": f"Tickets - {event['name']}"[:120],
            "metadata[order]": order["public_id"],
        }
        s = self._call(cfg, "POST", "/checkout/sessions", data, idem=payment["gateway_ref"])
        if not s.get("url") or not s.get("id"):
            raise GatewayError("Stripe did not return a checkout URL.")
        return StartResult("redirect", s["url"], gateway_txn_id=s["id"])

    def parse_webhook(self, cfg, headers, body):
        sig = headers.get("Stripe-Signature", "")
        if not cfg.stripe_webhook_secret or not sig:
            return GatewayEvent(False, "invalid", summary="no signature / not configured")
        parts = dict(p.split("=", 1) for p in sig.split(",") if "=" in p)
        ts = parts.get("t", "")
        v1s = [p.split("=", 1)[1] for p in sig.split(",") if p.startswith("v1=")]
        try:
            fresh = abs(time.time() - int(ts)) <= 300
        except ValueError:
            fresh = False
        expect = hmac.new(cfg.stripe_webhook_secret.encode(), f"{ts}.".encode() + body, hashlib.sha256).hexdigest()
        if not fresh or not any(hmac.compare_digest(expect, v) for v in v1s):
            return GatewayEvent(False, "invalid", summary="bad signature or stale timestamp")
        try:
            evt = json.loads(body)
            obj = evt["data"]["object"]
            etype = evt["type"]
        except (ValueError, KeyError):
            return GatewayEvent(False, "invalid", summary="bad payload")
        return self._from_session(evt.get("id", ""), etype, obj)

    @staticmethod
    def _from_session(evt_id, etype, obj):
        ref, sid = obj.get("client_reference_id"), obj.get("id")
        amount, cur = obj.get("amount_total"), (obj.get("currency") or "").upper()
        if etype in ("checkout.session.completed", "checkout.session.async_payment_succeeded"):
            status = "paid" if obj.get("payment_status") == "paid" else "pending"
        elif etype == "checkout.session.async_payment_failed":
            status = "failed"
        elif etype == "checkout.session.expired":
            status = "cancelled"
        else:
            status = "ignored"
        return GatewayEvent(True, evt_id or f"{etype}:{sid}", ref, sid, status, amount, cur, etype)

    def verify(self, cfg, payment):
        if not self.configured(cfg) or not payment["gateway_txn_id"]:
            return None
        try:
            s = self._call(cfg, "GET", "/checkout/sessions/" + urllib.parse.quote(payment["gateway_txn_id"]))
        except GatewayError:
            return None
        et = "checkout.session.completed" if s.get("payment_status") == "paid" else (
            "checkout.session.expired" if s.get("status") == "expired" else "pending")
        ev = self._from_session("", et, s)
        ev.event_key = f"verify:{s.get('id')}:{s.get('payment_status')}:{s.get('status')}"
        return ev
