"""PayHere (Sri Lanka) adapter - Visa / Mastercard on PayHere's hosted checkout.

Checkout request is authenticated with   md5(merchant_id + order_id + amount + currency + md5(secret).upper())
Payment notification (notify_url) is authenticated with
    md5sig = md5(merchant_id + order_id + payhere_amount + payhere_currency + status_code + md5(secret).upper())
Only fields we need are read from the notification; card data (even masked) is never stored.

NOT yet exercised against live PayHere - needs the client's merchant credentials (see README). Signature maths
follows PayHere's published checkout API and is covered by unit tests that sign notifications with a test secret.
"""
import base64
import hashlib
import hmac
import json
import urllib.parse
import urllib.request

from ..util import amount_str
from .base import Gateway, GatewayError, GatewayEvent, StartResult

STATUS = {"2": "paid", "0": "pending", "-1": "cancelled", "-2": "failed", "-3": "refunded"}


def _md5(s: str) -> str:
    return hashlib.md5(s.encode("utf-8")).hexdigest().upper()


def _to_minor(s: str) -> int:
    whole, _, frac = str(s).strip().partition(".")
    return int(whole) * 100 + int((frac + "00")[:2])


class PayHere(Gateway):
    name = "payhere"
    label = "PayHere"

    def configured(self, cfg):
        return bool(cfg.payhere_merchant_id and cfg.payhere_merchant_secret)

    def _checkout_url(self, cfg):
        return ("https://sandbox.payhere.lk/pay/checkout" if cfg.payhere_sandbox else "https://www.payhere.lk/pay/checkout")

    def start(self, cfg, order, payment, event, urls):
        if not self.configured(cfg):
            raise GatewayError("PayHere is not configured.")
        amount = amount_str(payment["amount_minor"])
        h = _md5(cfg.payhere_merchant_id + payment["gateway_ref"] + amount + payment["currency"] + _md5(cfg.payhere_merchant_secret))
        first, _, last = order["buyer_name"].partition(" ")
        fields = {
            "merchant_id": cfg.payhere_merchant_id, "return_url": urls["return"], "cancel_url": urls["cancel"], "notify_url": urls["notify"],
            "order_id": payment["gateway_ref"], "items": f"Tickets - {event['name']}"[:120], "currency": payment["currency"], "amount": amount,
            "first_name": first[:50] or "Guest", "last_name": (last or "-")[:50], "email": order["buyer_email"], "phone": order["buyer_phone"],
            "address": "-", "city": "-", "country": "Sri Lanka", "hash": h,
        }
        return StartResult("form", self._checkout_url(cfg), fields)

    def parse_webhook(self, cfg, headers, body):
        q = {k: v[0] for k, v in urllib.parse.parse_qs(body.decode("utf-8", "replace"), keep_blank_values=True).items()}
        need = ("merchant_id", "order_id", "payhere_amount", "payhere_currency", "status_code", "md5sig")
        if not self.configured(cfg) or any(k not in q for k in need):
            return GatewayEvent(False, "invalid", summary="missing fields or gateway not configured")
        expect = _md5(q["merchant_id"] + q["order_id"] + q["payhere_amount"] + q["payhere_currency"] + q["status_code"] + _md5(cfg.payhere_merchant_secret))
        if q["merchant_id"] != cfg.payhere_merchant_id or not hmac.compare_digest(expect, q["md5sig"].upper()):
            return GatewayEvent(False, "invalid", q.get("order_id"), summary="bad signature")
        try:
            amount = _to_minor(q["payhere_amount"])
        except ValueError:
            return GatewayEvent(False, "invalid", q.get("order_id"), summary="bad amount")
        pid = q.get("payment_id", "")
        return GatewayEvent(True, f"{pid}:{q['status_code']}:{q['order_id']}", q["order_id"], pid or None,
                            STATUS.get(q["status_code"], "ignored"), amount, q["payhere_currency"].upper(), f"status_code={q['status_code']}")

    def verify(self, cfg, payment):
        """Optional: PayHere Payment Retrieval API (needs EM_PAYHERE_APP_ID / _SECRET). Fails closed."""
        if not (cfg.payhere_app_id and cfg.payhere_app_secret):
            return None
        host = "https://sandbox.payhere.lk" if cfg.payhere_sandbox else "https://www.payhere.lk"
        try:
            basic = base64.b64encode(f"{cfg.payhere_app_id}:{cfg.payhere_app_secret}".encode()).decode()
            req = urllib.request.Request(host + "/merchant/v1/oauth/token", data=b"grant_type=client_credentials",
                                         headers={"Authorization": "Basic " + basic, "Content-Type": "application/x-www-form-urlencoded"})
            token = json.load(urllib.request.urlopen(req, timeout=10))["access_token"]
            req = urllib.request.Request(host + "/merchant/v1/payment/search?" + urllib.parse.urlencode({"order_id": payment["gateway_ref"]}),
                                         headers={"Authorization": "Bearer " + token})
            data = json.load(urllib.request.urlopen(req, timeout=10)).get("data") or []
        except Exception:
            return None
        for row in data:
            if str(row.get("status", "")).upper() == "RECEIVED":
                return GatewayEvent(True, f"verify:{row.get('payment_id')}", payment["gateway_ref"], str(row.get("payment_id")), "paid",
                                    _to_minor(row.get("amount", "0")), str(row.get("currency", "")).upper(), "retrieval API")
        return None
