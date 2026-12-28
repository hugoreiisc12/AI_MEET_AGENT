"""totp.py — código de verificação em duas etapas (RFC 6238), igual ao app autenticador."""
from __future__ import annotations

import base64
import hashlib
import hmac
import struct
import time

STEP_SECONDS = 30
DIGITS = 6


def totp_code(secret: str, now: float | None = None, digits: int = DIGITS) -> str:
    """Código TOTP (SHA-1) do segredo em base32; espaços e minúsculas são aceitos."""
    cleaned = secret.replace(" ", "").replace("-", "").upper()
    key = base64.b32decode(cleaned + "=" * (-len(cleaned) % 8))
    counter = int((time.time() if now is None else now) // STEP_SECONDS)
    digest = hmac.new(key, struct.pack(">Q", counter), hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    value = struct.unpack(">I", digest[offset:offset + 4])[0] & 0x7FFFFFFF
    return str(value % 10 ** digits).zfill(digits)
