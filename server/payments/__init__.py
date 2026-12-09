from .payhere import PayHere
from .stripe import Stripe

REGISTRY = {g.name: g() for g in (PayHere, Stripe)}


def active_gateway(cfg):
    """The configured gateway, or None. With None, checkout refuses to take payments (nothing is faked)."""
    gw = REGISTRY.get(cfg.gateway_name)
    return gw if gw and gw.configured(cfg) else None
