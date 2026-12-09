"""After-payment work that must not block the gateway's webhook: build PDFs, send the confirmation email.
Safe to run repeatedly (PDF creation and the outbox are idempotent)."""
import logging
import threading

from .db import DB
from .modules import emailer, pdfgen

log = logging.getLogger("em.postprocess")


def run(cfg, order_id):
    db = DB(cfg.db_path)
    try:
        pdfgen.ensure_order_pdfs(db, cfg, order_id)
        emailer.deliver_pending(db, cfg)
    except Exception:
        log.exception("post-payment processing failed for order %s (will be retried lazily)", order_id)
    finally:
        db.close()


def spawn(cfg, order_id):
    if getattr(cfg, "sync_postprocess", False):
        run(cfg, order_id)
    else:
        threading.Thread(target=run, args=(cfg, order_id), daemon=True, name=f"postprocess-{order_id}").start()
