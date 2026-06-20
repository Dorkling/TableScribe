"""Signed-cookie helpers for the UI login (stdlib HMAC, no extra dependency)."""

import base64
import hashlib
import hmac

COOKIE_NAME = "tablescribe_session"
_PAYLOAD = b"authenticated"


def _sign(token: str, payload: bytes) -> str:
    digest = hmac.new(token.encode(), payload, hashlib.sha256).digest()
    return base64.urlsafe_b64encode(digest).decode()


def make_cookie(token: str) -> str:
    return _sign(token, _PAYLOAD)


def verify_cookie(token: str, cookie_value: str | None) -> bool:
    if not cookie_value:
        return False
    return hmac.compare_digest(cookie_value, _sign(token, _PAYLOAD))
