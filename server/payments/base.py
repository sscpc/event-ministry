"""Payment gateway interface. To add a gateway: subclass Gateway, implement the four methods, register it in
payments/__init__.py. Card numbers never reach this server: customers pay on the gateway's hosted page."""
from dataclasses import dataclass, field


class GatewayError(RuntimeError):
    pass


@dataclass
class StartResult:
    kind: str                       # 'redirect' (HTTP redirect to url) or 'form' (auto-submitted POST form)
    url: str
    fields: dict = field(default_factory=dict)
    gateway_txn_id: str = None


@dataclass
class GatewayEvent:
    signature_valid: bool
    event_key: str                  # unique per delivery, used to ignore replays
    gateway_ref: str = None         # our reference (payments.gateway_ref)
    txn_id: str = None
    status: str = "ignored"         # paid | pending | failed | cancelled | refunded | ignored
    amount_minor: int = None
    currency: str = None
    summary: str = ""


class Gateway:
    name = "base"
    label = "Base"

    def configured(self, cfg) -> bool:
        raise NotImplementedError

    def start(self, cfg, order, payment, event, urls: dict) -> StartResult:
        raise NotImplementedError

    def parse_webhook(self, cfg, headers, body: bytes) -> GatewayEvent:
        """Authenticate (signature) and normalise a webhook delivery. Must set signature_valid=False on any doubt."""
        raise NotImplementedError

    def verify(self, cfg, payment):
        """Optional server-to-server status check. Return GatewayEvent or None when unsupported/unreachable
        (None never means 'paid')."""
        return None
