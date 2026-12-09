"""MODULE: QR codes.

Each ticket gets its own random token:  <22 random chars>.<8 char HMAC>.
The QR encodes only  {BASE_URL}/v/<token>  - no name, email or order data. The token is looked up in the
database at the gate, so a QR can never be reused for another ticket. The HMAC lets the server reject
forged/garbled tokens without touching the database.
"""
import hashlib
import hmac
import secrets

from reportlab.graphics import renderPDF
from reportlab.graphics.barcode.qr import QrCodeWidget
from reportlab.graphics.shapes import Drawing
from reportlab.lib import colors


def _mac(secret: str, body: str) -> str:
    return hmac.new(secret.encode(), b"qr1:" + body.encode(), hashlib.sha256).hexdigest()[:8]


def new_token(secret: str) -> str:
    body = secrets.token_urlsafe(16)                       # 128 bits of randomness
    return f"{body}.{_mac(secret, body)}"


def token_well_formed(secret: str, token: str) -> bool:
    if not token or len(token) > 64 or token.count(".") != 1:
        return False
    body, mac = token.split(".")
    return hmac.compare_digest(mac, _mac(secret, body))


def token_url(base_url: str, token: str) -> str:
    return f"{base_url}/v/{token}"


def extract_token(presented: str) -> str:
    """Accepts a scanned URL, a bare token or a ticket number and returns the token part (or the input)."""
    p = (presented or "").strip()
    if "/v/" in p:
        p = p.split("/v/", 1)[1].split("?")[0].split("#")[0]
    return p


def draw_qr(c, data: str, x: float, y: float, size: float, fg="#000000", bg="#FFFFFF"):
    """Draw a QR (error correction Q) with its lower-left corner at x,y. Always dark-on-light for scanners."""
    w = QrCodeWidget(data, barLevel="Q", barBorder=0)
    w.barFillColor = colors.HexColor(fg)
    w.barStrokeColor = colors.HexColor(fg)
    b = w.getBounds()
    bw, bh = b[2] - b[0], b[3] - b[1]
    d = Drawing(size, size, transform=[size / bw, 0, 0, size / bh, 0, 0])
    d.add(w)
    renderPDF.draw(d, c, x, y)


def matrix(data: str):
    """QR module matrix (error correction Q) using the smallest version that fits. Returns list of rows of bools."""
    from reportlab.graphics.barcode import qrencoder as qe
    for version in range(1, 41):
        code = qe.QRCode(version, qe.QRErrorCorrectLevel.Q)
        code.addData(data)
        try:
            code.make()
        except Exception:
            continue
        n = code.getModuleCount()
        return [[bool(code.isDark(r, c)) for c in range(n)] for r in range(n)]
    raise ValueError("data too long for a QR code")


def svg(data: str, quiet: int = 2) -> str:
    """Self-contained, crisp, scalable SVG of the QR (dark on light, with a quiet zone) for on-screen ticket display."""
    m = matrix(data)
    n = len(m)
    runs = []
    for y, row in enumerate(m):
        x = 0
        while x < n:
            if row[x]:
                s = x
                while x < n and row[x]:
                    x += 1
                runs.append(f"M{s + quiet} {y + quiet}h{x - s}v1h-{x - s}z")
            else:
                x += 1
    size = n + quiet * 2
    return (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {size} {size}" shape-rendering="crispEdges" role="img" aria-label="Ticket QR code">'
            f'<rect width="{size}" height="{size}" fill="#fff"/><path d="{"".join(runs)}" fill="#000"/></svg>')
