"""Sign-in pages: /login, /setup (first login), /logout and /account.

AoN Sign-In Spec 1.0.1. Every POST here passes the spec's cross-site check
(``check_write``) and the per-client, per-username rate limit (S-RATE-1).
"""

from __future__ import annotations

from pathlib import Path

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from .. import auth
from ..aon_signin import (
    MIN_PASSWORD_LEN,
    SESSION_MAX_AGE,
    SetupBusyError,
    limit_key,
    session_cookie,
)
from .security import (
    COOKIE,
    client,
    is_https,
    require_write_allowed,
    safe_next,
    signed_in,
)

WEB = Path(__file__).resolve().parent.parent / "web"
templates = Jinja2Templates(directory=str(WEB / "templates"))

router = APIRouter()

MAX_FIELD = 1024  # longer usernames or codes are never valid; passwords cap at 256 bytes


def _page(request: Request, name: str, status: int = 200, **ctx) -> HTMLResponse:
    ctx.setdefault("error", "")
    ctx.setdefault("min_len", MIN_PASSWORD_LEN)
    resp = templates.TemplateResponse(request, name, ctx, status_code=status)
    resp.headers["Cache-Control"] = "no-store"
    return resp


def _start_session(request: Request, user_id: int, target: str) -> RedirectResponse:
    token = auth.create_session(user_id)
    resp = RedirectResponse(safe_next(target), status_code=303)
    resp.set_cookie(**session_cookie(COOKIE, token, is_https(request), SESSION_MAX_AGE))
    return resp


# --------------------------------------------------------------------- login


@router.get("/login", response_class=HTMLResponse)
def login_form(request: Request, next: str = "/admin"):
    if auth.ensure_setup():
        return RedirectResponse("/setup", status_code=303)
    if signed_in(request) is not None:
        return RedirectResponse(safe_next(next), status_code=303)
    return _page(request, "login.html", next=safe_next(next), username=auth.auth_username())


@router.post("/login", response_class=HTMLResponse)
def login(request: Request, username: str = Form(""), password: str = Form(""),
          next: str = Form("/admin")):
    require_write_allowed(request)
    if auth.ensure_setup():
        return RedirectResponse("/setup", status_code=303)
    username = username.strip()[:MAX_FIELD]
    addr, _ = client(request)
    key = limit_key(addr, username)
    ctx = {"next": safe_next(next), "username": username}
    if auth.LIMITER.blocked(key):
        auth.log_event(f"sign-in refused user={username!r} client={addr} reason=rate-limited")
        return _page(request, "login.html", 429,
                     error="Too many failed tries. Wait 15 minutes and try again.", **ctx)
    user_id = auth.authenticate(username, password[:MAX_FIELD])
    if user_id is None:
        auth.LIMITER.fail(key)
        auth.log_event(f"sign-in failed user={username!r} client={addr} reason=bad-credentials")
        # Same answer for an unknown user and a wrong password (S-RATE-3).
        return _page(request, "login.html", 401, error="Wrong username or password.", **ctx)
    auth.LIMITER.success(key)
    auth.log_event(f"sign-in ok user={username!r} client={addr}")
    return _start_session(request, user_id, next)


# ---------------------------------------------------------------- first login


def _setup_ctx(request: Request) -> dict:
    _, local = client(request)
    return {"username": auth.auth_username(), "local": local}


@router.get("/setup", response_class=HTMLResponse)
def setup_form(request: Request):
    if not auth.ensure_setup():
        return RedirectResponse("/login", status_code=303)
    ctx = _setup_ctx(request)
    return _page(request, "setup.html", 200 if ctx["local"] else 403, **ctx)


@router.post("/setup", response_class=HTMLResponse)
def setup(request: Request, code: str = Form(""), password: str = Form(""),
          repeat: str = Form("")):
    require_write_allowed(request)
    if not auth.ensure_setup():
        return RedirectResponse("/login", status_code=303)
    ctx = _setup_ctx(request)
    addr, local = client(request)
    name = ctx["username"]
    # First login only from the server itself or the LAN (S-SETUP-6). Traffic
    # through a tunnel or untrusted proxy is never local (S-NET-4).
    if not local:
        auth.log_event(f"setup refused user={name!r} client={addr} reason=not-local")
        return _page(request, "setup.html", 403, **ctx)
    key = limit_key(addr, name)
    if auth.LIMITER.blocked(key):
        auth.log_event(f"setup refused user={name!r} client={addr} reason=rate-limited")
        return _page(request, "setup.html", 429,
                     error="Too many failed tries. Wait 15 minutes and try again.", **ctx)
    try:
        claimed = auth.claim(code[:MAX_FIELD], password[:MAX_FIELD], repeat[:MAX_FIELD])
    except auth.ClaimError as e:
        # Right code, refused password: the code stays valid, the try is not counted.
        return _page(request, "setup.html", 400, error=str(e), **ctx)
    except SetupBusyError:
        return _page(request, "setup.html", 409,
                     error="Another first login is running. Try again in a moment.", **ctx)
    if claimed is None:
        auth.LIMITER.fail(key)
        auth.log_event(f"setup failed user={name!r} client={addr} reason=wrong-code")
        return _page(request, "setup.html", 401,
                     error="Wrong setup code. Copy it from the container log.", **ctx)
    auth.LIMITER.success(key)
    auth.log_event(f"setup ok user={claimed!r} client={addr} (first password set)")
    user_id = auth.authenticate(claimed, password)
    if user_id is None:  # cannot happen: the password was just saved
        return RedirectResponse("/login", status_code=303)
    return _start_session(request, user_id, "/admin")


# ------------------------------------------------------------------- session


@router.post("/logout")
def logout(request: Request):
    require_write_allowed(request)
    user = signed_in(request)
    auth.end_session(request.cookies.get(COOKIE, ""))
    if user is not None:
        auth.log_event(f"sign-out user={user.username!r} client={client(request)[0]}")
    resp = RedirectResponse("/", status_code=303)
    resp.set_cookie(**session_cookie(COOKIE, "", is_https(request), 0))
    return resp


@router.get("/account", response_class=HTMLResponse)
def account_form(request: Request):
    user = signed_in(request)
    if user is None:
        return RedirectResponse("/login?next=/account", status_code=303)
    return _page(request, "account.html", user=user, done=False)


@router.post("/account", response_class=HTMLResponse)
def account(request: Request, current: str = Form(""), password: str = Form(""),
            repeat: str = Form("")):
    require_write_allowed(request)
    user = signed_in(request)
    if user is None:
        return RedirectResponse("/login?next=/account", status_code=303)
    addr, _ = client(request)
    key = limit_key(addr, user.username)
    if auth.LIMITER.blocked(key):
        return _page(request, "account.html", 429, user=user, done=False,
                     error="Too many failed tries. Wait 15 minutes and try again.")
    err = auth.change_password(user.user_id, current[:MAX_FIELD], password[:MAX_FIELD],
                               repeat[:MAX_FIELD], request.cookies.get(COOKIE, ""))
    if err:
        if err == "The current password is wrong.":
            auth.LIMITER.fail(key)
        auth.log_event(f"password change failed user={user.username!r} client={addr}")
        return _page(request, "account.html", 400, user=user, done=False, error=err)
    auth.LIMITER.success(key)
    auth.log_event(f"password changed user={user.username!r} client={addr} "
                   "(other sessions ended)")
    return _page(request, "account.html", user=user, done=True)
