"""Payment gateway notifications. CSRF-exempt by design (the gateway cannot hold our session); authenticated by
the gateway's signature instead. Rejected signatures get 400; internal errors get 500 so the gateway retries."""
import logging

from flask import Blueprint, g, request

from .. import postprocess
from ..modules import payment_service
from ..security import rate_limit

bp = Blueprint("webhooks", __name__)
log = logging.getLogger("em.webhooks")


@bp.post("/webhooks/<gateway>")
@rate_limit("webhook", 240, 60)
def receive(gateway):
    body = request.get_data(cache=False, as_text=False)
    if len(body) > 64 * 1024:
        return "too large", 413
    try:
        status, text, order_id = payment_service.handle_webhook(g.db, g.cfg, gateway, request.headers, body)
    except Exception:
        log.exception("webhook processing failed")
        return "error", 500
    if order_id:
        postprocess.spawn(g.cfg, order_id)
    return text, status
