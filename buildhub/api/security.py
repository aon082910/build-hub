"""Access control for the pages that change the catalog (AoN Sign-In Spec 1.0.1).

Gated routes: ``/admin`` and its POST actions, the merge and split buttons on the
product page, catalog import, and the AI parts-list draft (``/bom/generate``).
Browsing, search, the bulk-pricing form and the read-only JSON API stay open, as
in earlier releases.

A gated route accepts either of:

* a browser session from ``/login`` (cookie ``buildhub_session``), for an account
  with the ``admin`` role. Writes must pass the spec's cross-site check
  (``check_write``: S-CSRF-4, S-CSRF-1, S-CSRF-6, S-CSRF-2), or
* the machine token ``BUILDHUB_ADMIN_TOKEN``, sent as ``Authorization: Bearer
  <token>`` or as the HTTP Basic password (any username). This is the path scripts
  used before 1.2.0 and it keeps working. Without a cookie, a token request skips
  the cross-site check (S-CSRF-3) unless it carries browser headers (``Origin`` or
  ``Sec-Fetch-Site``); then it must pass ``check_write`` too.

Being on localhost or the LAN is never enough on its own any more: a Cloudflare
tunnel or reverse proxy on the same host makes internet traffic arrive from
127.0.0.1 or the Docker bridge (S-NET-4).

No ``WWW-Authenticate`` challenge is sent, so browsers show the sign-in page
instead of their own Basic dialog. HTML GETs are redirected to ``/login``.
"""

from __future__ import annotations

import base64
import binascii
import hmac
import os
from dataclasses import dataclass
from typing import Optional
from urllib.parse import quote

from fastapi import HTTPException, Request, status

from .. import auth

COOKIE = "buildhub_session"


def admin_token() -> str:
    return os.environ.get("BUILDHUB_ADMIN_TOKEN", "").strip()


# ------------------------------------------------------------------ requests


def peer(request: Request) -> str:
    """The socket peer. uvicorn runs with proxy_headers=False, so this is the real
    connection, never a value taken from X-Forwarded-For."""
    return (request.client.host if request.client else "") or ""


def client(request: Request) -> tuple[str, bool]:
    """(client address, is local) per S-NET-3 and S-NET-4."""
    return auth.proxies().client(peer(request), request.headers)


def is_https(request: Request) -> bool:
    return auth.proxies().is_https(peer(request), request.headers,
                                   tls=request.url.scheme == "https")


def write_allowed(request: Request) -> bool:
    """The spec's cross-site check for a write (safe methods pass)."""
    return auth.proxies().check_write(
        request.method, request.headers.get("host", ""), peer(request),
        request.headers, auth.cors_origins())


def require_write_allowed(request: Request) -> None:
    if not write_allowed(request):
        auth.log_event(f"refused cross-site {request.method} {request.url.path} "
                       f"client={client(request)[0]}")
        raise HTTPException(status.HTTP_403_FORBIDDEN,
                            "Cross-site request refused. Reload the page and try again.")


def _supplied_token(request: Request) -> str:
    """The token from ``Authorization: Bearer`` or the HTTP Basic password."""
    header = request.headers.get("authorization", "")
    scheme, _, value = header.partition(" ")
    scheme = scheme.lower()
    value = value.strip()
    if scheme == "bearer":
        return value
    if scheme == "basic":
        try:
            decoded = base64.b64decode(value, validate=True).decode("utf-8")
        except (binascii.Error, UnicodeDecodeError, ValueError):
            return ""
        return decoded.partition(":")[2]
    return ""


def token_ok(request: Request) -> bool:
    want = admin_token()
    got = _supplied_token(request)
    if not want or not got:
        return False
    # compare_digest, not ==, so a wrong token cannot be recovered by timing.
    return hmac.compare_digest(got.encode("utf-8"), want.encode("utf-8"))


def signed_in(request: Request) -> Optional[auth.SignedIn]:
    """The signed-in account for this request's session cookie, if any."""
    cached = getattr(request.state, "signed_in", False)
    if cached is not False:
        return cached
    user = auth.resolve_session(request.cookies.get(COOKIE, ""))
    request.state.signed_in = user
    return user


def safe_next(target: str) -> str:
    """Only same-site paths may be a redirect target after sign-in."""
    if not target.startswith("/") or target.startswith("//") or "\\" in target:
        return "/admin"
    return target


@dataclass(frozen=True)
class Caller:
    """Who passed require_admin: a signed-in account, or the machine token."""

    username: str
    via: str  # "session" or "token"


def require_admin(request: Request) -> Caller:
    """Gate a route that changes the catalog. Raises 303/401/403 otherwise."""
    user = signed_in(request)
    if user is not None:
        if user.role != "admin":
            raise HTTPException(status.HTTP_403_FORBIDDEN, "This account cannot change the catalog.")
        require_write_allowed(request)
        return Caller(user.username, "session")

    if token_ok(request):
        browserish = (COOKIE in request.cookies or "origin" in request.headers
                      or "sec-fetch-site" in request.headers)
        if browserish:
            require_write_allowed(request)
        return Caller("token", "token")

    # Not signed in. While the first account has no password, make sure the code
    # is in the log, so the person who follows the redirect can use it.
    auth.ensure_setup()
    if request.method in ("GET", "HEAD") and "text/html" in request.headers.get("accept", ""):
        target = request.url.path + (f"?{request.url.query}" if request.url.query else "")
        raise HTTPException(status.HTTP_303_SEE_OTHER, "Sign in required.",
                            headers={"Location": "/login?next=" + quote(target, safe="")})
    raise HTTPException(status.HTTP_401_UNAUTHORIZED,
                        "Sign in at /login, or send BUILDHUB_ADMIN_TOKEN as a Bearer token.")
