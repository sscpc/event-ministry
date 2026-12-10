"""Small shared helpers (money, time zones)."""
import secrets
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

CROCKFORD = "0123456789ABCDEFGHJKMNPQRSTVWXYZ"


def fmt_money(minor: int, currency: str) -> str:
    return f"{currency} {minor / 100:,.2f}"


def amount_str(minor: int) -> str:
    """Plain '2500.00' form used when talking to gateways (no thousands separator)."""
    return f"{minor // 100}.{minor % 100:02d}"


def parse_money(text: str) -> int:
    """'2,500.50' -> 250050 (minor units). Raises ValueError."""
    t = (text or "").replace(",", "").strip()
    if not t or t.count(".") > 1 or not t.replace(".", "").isdigit():
        raise ValueError("Enter an amount like 2500 or 2500.00.")
    whole, _, frac = t.partition(".")
    if len(frac) > 2:
        raise ValueError("Amounts can have at most 2 decimal places.")
    return int(whole or 0) * 100 + int((frac + "00")[:2])


def random_id(n: int = 10) -> str:
    return "".join(secrets.choice(CROCKFORD) for _ in range(n))


def local_to_utc(local_str: str, tz: str):
    """'2026-11-29T18:30' entered in the event time zone -> UTC ISO string. Empty -> None."""
    if not local_str:
        return None
    dt = datetime.strptime(local_str, "%Y-%m-%dT%H:%M").replace(tzinfo=ZoneInfo(tz))
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def utc_to_local_input(utc_str: str, tz: str) -> str:
    if not utc_str:
        return ""
    dt = datetime.strptime(utc_str, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).astimezone(ZoneInfo(tz))
    return dt.strftime("%Y-%m-%dT%H:%M")


def utc_to_local_text(utc_str: str, tz: str) -> str:
    if not utc_str:
        return ""
    dt = datetime.strptime(utc_str, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc).astimezone(ZoneInfo(tz))
    return dt.strftime("%d %b %Y, %H:%M")


def nice_date(d: str) -> str:
    return datetime.strptime(d, "%Y-%m-%d").strftime("%A, %d %B %Y")
