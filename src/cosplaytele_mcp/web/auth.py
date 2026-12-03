"""API-key authentication for the web UI.

Three credentials are accepted: ``Authorization: Bearer <key>``,
``X-API-Key: <key>``, and a signed session cookie. The cookie matters because
``<img src>`` requests cannot carry an Authorization header, and the image proxy
must not be reachable without credentials.
"""

from __future__ import annotations

import hashlib
import hmac
import time
from http.cookies import SimpleCookie
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from starlette.requests import Request

COOKIE_NAME = "cosplaytele_session"
COOKIE_MAX_AGE = 30 * 24 * 3600


def _digest(value: str) -> bytes:
    return hashlib.sha256(value.encode("utf-8")).digest()


class WebAuth:
    def __init__(
        self,
        api_key: str,
        *,
        cookie_max_age: int = COOKIE_MAX_AGE,
        secure_cookie: bool = False,
    ) -> None:
        if not api_key:
            raise ValueError("api_key must not be empty")
        self._key = _digest(api_key)
        self._secret = hmac.new(self._key, b"cosplaytele-session", hashlib.sha256).digest()
        self.cookie_max_age = cookie_max_age
        self.secure_cookie = secure_cookie

    def _matches_key(self, candidate: str | None) -> bool:
        return bool(candidate) and hmac.compare_digest(_digest(candidate), self._key)

    def _sign(self, expires: int) -> str:
        message = f"v1.{expires}".encode()
        return hmac.new(self._secret, message, hashlib.sha256).hexdigest()

    def issue_cookie(self, *, now: float | None = None) -> str:
        expires = int((now or time.time()) + self.cookie_max_age)
        return f"v1.{expires}.{self._sign(expires)}"

    def verify_cookie(self, value: str | None, *, now: float | None = None) -> bool:
        if not value:
            return False
        parts = value.split(".")
        if len(parts) != 3 or parts[0] != "v1":
            return False
        _, raw_expires, signature = parts
        try:
            expires = int(raw_expires)
        except ValueError:
            return False
        if expires < (now or time.time()):
            return False
        return hmac.compare_digest(signature, self._sign(expires))

    def authorized(self, request: Request) -> bool:
        header = request.headers.get("authorization", "")
        if header[:7].lower() == "bearer " and self._matches_key(header[7:].strip()):
            return True
        if self._matches_key(request.headers.get("x-api-key")):
            return True
        cookie = SimpleCookie()
        try:
            cookie.load(request.headers.get("cookie", ""))
        except Exception:
            return False
        morsel = cookie.get(COOKIE_NAME)
        return bool(morsel and self.verify_cookie(morsel.value))

    def check_token(self, token: str | None) -> bool:
        return self._matches_key((token or "").strip())

    def set_cookie_header(self, *, now: float | None = None) -> str:
        value = self.issue_cookie(now=now)
        parts = [
            f"{COOKIE_NAME}={value}",
            "Path=/",
            "HttpOnly",
            "SameSite=Strict",
            f"Max-Age={self.cookie_max_age}",
        ]
        if self.secure_cookie:
            parts.append("Secure")
        return "; ".join(parts)

    def clear_cookie_header(self) -> str:
        parts = [f"{COOKIE_NAME}=", "Path=/", "HttpOnly", "SameSite=Strict", "Max-Age=0"]
        if self.secure_cookie:
            parts.append("Secure")
        return "; ".join(parts)
