"""Access control (AoN Sign-In Spec 2.0.1).

The whole app needs a sign-in: every page, ``/api/*``, the CSV exports and
``/media``. Only ``/login``, ``/login/code`` (the optional second step), ``/setup``,
``/logout``, ``/healthz``, the single sign-on start and callback, and ``/static/``
are open (Joseph's answer to open question 7 in the Shared Sign-In note, the same
rule as SourceHub). ``signin_middleware`` enforces this; ``require_admin`` on the
routes that change the catalog also checks the account's role.

A request is let in with either of:

* a browser session from ``/login`` (cookie ``buildhub_session``). Routes that
  change the catalog also need the ``admin`` role. Writes must pass the spec's cross-site check
  (``check_write``: S-CSRF-4, S-CSRF-1, S-CSRF-6, S-CSRF-2), or
* an API token (S-TOK-1, ``tokens.py``): ``Authorization: Bearer bh_...``, made on Account > API tokens. Scope
  ``read`` opens GET, HEAD and OPTIONS; scope ``full`` opens everything the old environment token opened. Neither
  opens ``/account/*``. Or
* the old machine token ``BUILDHUB_ADMIN_TOKEN`` (S-TOK-2), as a Bearer token or the HTTP Basic password (any
  username), until ``tokens.LEGACY_CUTOFF``; refused after it. It opens every route like before.
  Without a cookie, a token request skips the cross-site check (S-CSRF-3) unless it carries browser headers
  (``Origin`` or ``Sec-Fetch-Site``); then it must pass ``check_write`` too.

Being on localhost or the LAN is never enough on its own any more: a Cloudflare
tunnel or reverse proxy on the same host makes internet traffic arrive from
127.0.0.1 or the Docker bridge (S-NET-4).

No ``WWW-Authenticate`` challenge is sent, so browsers show the sign-in page
instead of their own Basic dialog. HTML GETs are redirected to ``/login``.
"""

from __future__ import annotations

import base64
import binascii
from dataclasses import dataclass
from typing import Optional
from urllib.parse import quote

from fastapi import HTTPException, Request, status
from fastapi.responses import JSONResponse, RedirectResponse, Response
from starlette.concurrency import run_in_threadpool

from .. import auth, tokens

COOKIE = "buildhub_session"

# Reachable without signing in.
OPEN_PATHS = frozenset({"/login", "/login/code", "/setup", "/logout", "/healthz",
                        "/auth/oidc/start", "/auth/oidc/callback"})
OPEN_PREFIXES = ("/static/",)
SAFE_METHODS = ("GET", "HEAD", "OPTIONS")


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


@dataclass(frozen=True)
class Caller:
    """Who passed require_admin: a signed-in account, or a token. ``scope`` is "full" for a session."""

    username: str
    via: str  # "session" or "token"
    scope: str = "full"
    legacy: bool = False  # the old BUILDHUB_ADMIN_TOKEN (S-TOK-2)


def token_caller(request: Request) -> Optional[Caller]:
    """The token that signs this request in, or None. A new token (``bh_``) must come as a Bearer token; the old
    environment token also as the HTTP Basic password (S-TOK-2). Neither is ever logged."""
    cached = getattr(request.state, "token_caller", False)
    if cached is not False:
        return cached
    got = _supplied_token(request)
    caller: Optional[Caller] = None
    if got.startswith(tokens.PREFIX):
        if request.headers.get("authorization", "").lower().startswith("bearer "):
            info = tokens.lookup(got)
            if info is not None:
                caller = Caller(f"token:{info.name}", "token", info.scope)
    elif tokens.legacy_matches(got):
        tokens.warn_legacy_used(auth.log_event)
        caller = Caller("token", "token", "full", legacy=True)
    request.state.token_caller = caller
    return caller


def token_ok(request: Request) -> bool:
    return token_caller(request) is not None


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
        return "/"
    if target.split("?", 1)[0] in OPEN_PATHS:
        return "/"
    return target


def _browserish(request: Request) -> bool:
    return (COOKIE in request.cookies or "origin" in request.headers
            or "sec-fetch-site" in request.headers)


def _login_redirect(request: Request) -> str:
    target = request.url.path + (f"?{request.url.query}" if request.url.query else "")
    return "/login?next=" + quote(target, safe="")


def _wants_html(request: Request) -> bool:
    return (request.method in ("GET", "HEAD")
            and "text/html" in request.headers.get("accept", ""))


_CROSS_SITE = "Cross-site request refused. Reload the page and try again."
_SIGN_IN = "Sign in at /login, or send an API token as a Bearer token (Account > API tokens)."


async def signin_middleware(request: Request, call_next) -> Response:
    """Let a request through only with a session or the machine token."""
    response = await _signin(request, call_next)
    # S-CSRF-6 (2.0.1): a plain-HTTP LAN browser sends no Sec-Fetch-Site, so the app's own forms must keep
    # a real Origin. "no-referrer" would turn it into "null"; same-origin keeps it and hides it from others.
    response.headers.setdefault("Referrer-Policy", "same-origin")
    return response


async def _signin(request: Request, call_next) -> Response:
    path = request.url.path
    if path in OPEN_PATHS or path.startswith(OPEN_PREFIXES):
        return await call_next(request)

    user = await run_in_threadpool(signed_in, request)
    if user is not None:
        if request.method not in SAFE_METHODS and not write_allowed(request):
            auth.log_event(f"refused cross-site {request.method} {path} client={client(request)[0]}")
            return JSONResponse({"detail": _CROSS_SITE}, status_code=403)
        return await call_next(request)

    caller = await run_in_threadpool(token_caller, request)
    if caller is not None:
        if not caller.legacy and path.startswith("/account"):
            return JSONResponse({"detail": "API tokens do not open the account pages."}, status_code=403)
        if caller.scope == "read" and request.method not in SAFE_METHODS:
            return JSONResponse({"detail": "This API token is read-only."}, status_code=403)
        if request.method not in SAFE_METHODS and _browserish(request) and not write_allowed(request):
            auth.log_event(f"refused cross-site {request.method} {path} client={client(request)[0]}")
            return JSONResponse({"detail": _CROSS_SITE}, status_code=403)
        return await call_next(request)

    # Not signed in. While the first account has no password, make sure the code
    # is in the log, so the person who follows the redirect can use it.
    unclaimed = await run_in_threadpool(auth.ensure_setup)
    if _wants_html(request):
        return RedirectResponse("/setup" if unclaimed else _login_redirect(request), status_code=303)
    return JSONResponse({"detail": _SIGN_IN}, status_code=401)


def require_admin(request: Request) -> Caller:
    """Gate a route that changes the catalog to admins. Raises 303/401/403 otherwise."""
    user = signed_in(request)
    if user is not None:
        if user.role != "admin":
            raise HTTPException(status.HTTP_403_FORBIDDEN, "This account cannot change the catalog.")
        require_write_allowed(request)
        return Caller(user.username, "session")

    caller = token_caller(request)
    if caller is not None:
        if caller.scope == "read":
            raise HTTPException(status.HTTP_403_FORBIDDEN, "This API token is read-only.")
        if _browserish(request):
            require_write_allowed(request)
        return caller

    # The middleware normally answers first; this covers the app without it.
    auth.ensure_setup()
    if _wants_html(request):
        raise HTTPException(status.HTTP_303_SEE_OTHER, "Sign in required.",
                            headers={"Location": _login_redirect(request)})
    raise HTTPException(status.HTTP_401_UNAUTHORIZED, _SIGN_IN)
