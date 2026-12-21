"""Sign-in pages: /login, /login/code, /setup (first login), /logout, /account and
/account/security, plus the single sign-on routes /auth/oidc/*.

AoN Sign-In Spec 2.0.1. Every POST here passes the spec's cross-site check
(``check_write``) and the per-client, per-username rate limit (S-RATE-1).

* Optional second step (S-2FA-5): when it is on, a right password makes no session; it
  starts a 5-minute pending step (cookie ``buildhub_step``) and ``/login/code`` asks for
  the code. Set up on ``/account/security``; state and rules are in ``aon_signin/one_account.py``.
* Single sign-on (S-OIDC-*) is off until OIDC_ISSUER, OIDC_CLIENT_ID and
  OIDC_REDIRECT_URL are set; while off its routes answer 404. Only the admin's hand bind
  on ``/account/security`` links it (S-OIDC-8).
"""

from __future__ import annotations

from pathlib import Path
from urllib.parse import quote

from fastapi import APIRouter, Form, HTTPException, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from .. import auth
from ..aon_signin import (
    MIN_PASSWORD_LEN,
    OIDC_STATE_TTL,
    SECOND_STEP_TTL,
    SESSION_MAX_AGE,
    SetupBusyError,
    hash_token,
    limit_key,
    session_cookie,
)
from ..aon_signin.one_account import (BLOCKED as S_BLOCKED, BUSY, DONE, ENDED, LINKED, STEP as S_STEP,
                                     SecondStepError, qr_data_uri)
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
STEP_COOKIE = "buildhub_step"  # pending second step (S-2FA-5), 5 minutes
OIDC_COOKIE = "buildhub_oidc"  # single sign-on browser binding (S-OIDC-3), 10 minutes
SECURITY_PAGE = "/account/security"


def _page(request: Request, name: str, status: int = 200, **ctx) -> HTMLResponse:
    ctx.setdefault("error", "")
    ctx.setdefault("min_len", MIN_PASSWORD_LEN)
    ctx.setdefault("sso", auth.sso_settings().enabled)
    resp = templates.TemplateResponse(request, name, ctx, status_code=status)
    resp.headers["Cache-Control"] = "no-store"
    return resp


def _start_session(request: Request, user_id: int, target: str, method: str = "password") -> RedirectResponse:
    auth.end_session(request.cookies.get(COOKIE, ""))  # never keep an old token (S-SESS-5)
    token = auth.create_session(user_id, method)
    target = safe_next(target)
    if auth.security().is_on() and auth.security().backup_left() == 0:
        target = SECURITY_PAGE + "?msg=" + quote("You have no backup codes left. Make a new set below.")
    resp = RedirectResponse(target, status_code=303)
    resp.set_cookie(**session_cookie(COOKIE, token, is_https(request), SESSION_MAX_AGE))
    return resp


def _msg(request: Request) -> str:
    return (request.query_params.get("msg") or "")[:200]


def _clear(request: Request, resp, name: str):
    resp.set_cookie(**session_cookie(name, "", is_https(request), 0))
    return resp


def _step_redirect(request: Request, token: str, target: str = "/") -> RedirectResponse:
    resp = RedirectResponse("/login/code?next=" + quote(safe_next(target), safe=""), status_code=303)
    resp.set_cookie(**session_cookie(STEP_COOKIE, token, is_https(request), SECOND_STEP_TTL))
    return resp


def _first_id() -> int:
    from ..db.session import session_scope

    with session_scope() as s:
        auth.ensure_first_user(s)
        return auth.first_user(s).id


def _password_session(request: Request) -> bool:
    user = signed_in(request)
    return user is not None and user.method == "password"


# --------------------------------------------------------------------- login


@router.get("/login", response_class=HTMLResponse)
def login_form(request: Request, next: str = "/"):
    if auth.ensure_setup():
        return RedirectResponse("/setup", status_code=303)
    if signed_in(request) is not None:
        return RedirectResponse(safe_next(next), status_code=303)
    return _page(request, "login.html", next=safe_next(next), username=auth.auth_username(),
                 error=_msg(request))


@router.post("/login", response_class=HTMLResponse)
def login(request: Request, username: str = Form(""), password: str = Form(""),
          next: str = Form("/")):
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
    if auth.second_step_on(user_id):
        # S-2FA-5: no session and no limiter success until the code is right (begin_step counts it).
        auth.end_session(request.cookies.get(COOKIE, ""))
        begun = auth.two().begin_step(addr)
        if begun.result == BUSY:  # too many second steps are waiting: no session, no token
            return _page(request, "login.html", 503, error=begun.message, **ctx)
        return _step_redirect(request, begun.token, next)
    auth.LIMITER.success(key)
    auth.log_event(f"sign-in ok user={username!r} client={addr}")
    return _start_session(request, user_id, next)


# ---------------------------------------------------------- second step (S-2FA-5)


@router.get("/login/code", response_class=HTMLResponse)
def code_form(request: Request, next: str = "/"):
    if not auth.two().steps.peek(request.cookies.get(STEP_COOKIE, "")):
        return _clear(request, RedirectResponse("/login", status_code=303), STEP_COOKIE)
    return _page(request, "code.html", next=safe_next(next))


@router.post("/login/code", response_class=HTMLResponse)
def code_submit(request: Request, code: str = Form(""), cancel: str = Form(""),
                next: str = Form("/")):
    require_write_allowed(request)
    token = request.cookies.get(STEP_COOKIE, "")
    if cancel:
        auth.two().cancel_step(token)
        return _clear(request, RedirectResponse("/login", status_code=303), STEP_COOKIE)
    out = auth.two().finish_step(client(request)[0], token, code[:MAX_FIELD])
    if out.result == DONE:
        return _clear(request, _start_session(request, _first_id(), next, out.via), STEP_COOKIE)
    if out.result == ENDED:
        return _clear(request, RedirectResponse("/login?msg=" + quote(out.message), status_code=303),
                      STEP_COOKIE)
    return _page(request, "code.html", 429 if out.result == S_BLOCKED else 401,
                 next=safe_next(next), error=out.message)


# -------------------------------------------------------- single sign-on (S-OIDC-*)


def _sso_on() -> None:
    """Every SSO route answers 404 while single sign-on is off."""
    if not auth.sso_settings().enabled:
        raise HTTPException(404)


def _sso_redirect(request: Request, start) -> RedirectResponse:
    resp = RedirectResponse(start.url, status_code=302)
    resp.set_cookie(**session_cookie(OIDC_COOKIE, start.binding, is_https(request), OIDC_STATE_TTL))
    return resp


@router.get("/auth/oidc/start")
def oidc_start(request: Request):
    _sso_on()
    out, start = auth.two().sso_start(client(request)[0])
    if start is None:
        return RedirectResponse("/login?msg=" + quote(out.message), status_code=303)
    return _sso_redirect(request, start)


@router.get("/auth/oidc/link")
def oidc_link(request: Request):
    _sso_on()
    if not _password_session(request):
        return RedirectResponse(SECURITY_PAGE + "?msg=" + quote("Sign in with your password to link single sign-on."),
                                status_code=303)
    out, start = auth.two().link_start(client(request)[0], hash_token(request.cookies.get(COOKIE, "")))
    if start is None:
        return RedirectResponse(SECURITY_PAGE + "?msg=" + quote(out.message), status_code=303)
    return _sso_redirect(request, start)


@router.get("/auth/oidc/callback")
def oidc_callback(request: Request):
    _sso_on()
    user = signed_in(request)
    out = auth.two().sso_finish(client(request)[0], dict(request.query_params),
                                request.cookies.get(OIDC_COOKIE, ""),
                                user.username if user else None, _password_session(request))
    if out.result == LINKED:
        resp = RedirectResponse(SECURITY_PAGE + "?msg=" + quote("Single sign-on is linked to this account."),
                                status_code=303)
    elif out.result == DONE:
        resp = _start_session(request, _first_id(), "/", "sso")
    elif out.result == S_STEP:
        auth.end_session(request.cookies.get(COOKIE, ""))
        resp = _step_redirect(request, out.token)
        resp.set_cookie(**session_cookie(COOKIE, "", is_https(request), 0))
    else:
        where = SECURITY_PAGE if user else "/login"
        resp = RedirectResponse(where + "?msg=" + quote(out.message), status_code=303)
    return _clear(request, resp, OIDC_COOKIE)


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
    return _start_session(request, user_id, "/")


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


# ------------------------------------------- second step and SSO link (aon_signin/one_account.py)


def _security_page(request: Request, user, status: int = 200, **ctx) -> HTMLResponse:
    sec, sso = auth.security(), auth.sso_settings()
    ctx.setdefault("msg", _msg(request))
    return _page(request, "account_security.html", status, user=user, on=sec.is_on(),
                 backup_left=sec.backup_left(), sso=sso.enabled, linked=bool(sec.oidc_key()),
                 password_session=_password_session(request), provider_2fa=sso.provider_2fa, **ctx)


def _security_user(request: Request, write: bool = True):
    if write:
        require_write_allowed(request)
    return signed_in(request)


def _to_login():
    return RedirectResponse("/login?next=" + quote(SECURITY_PAGE, safe=""), status_code=303)


@router.get("/account/security", response_class=HTMLResponse)
def security_form(request: Request):
    user = _security_user(request, write=False)
    if user is None:
        return _to_login()
    return _security_page(request, user)


@router.post("/account/security/on", response_class=HTMLResponse)
def security_on(request: Request, password: str = Form("")):
    user = _security_user(request)
    if user is None:
        return _to_login()
    err = auth.confirm_owner(user.user_id, client(request)[0], password[:MAX_FIELD], "")
    if err:
        return _security_page(request, user, 400, error=err)
    try:
        secret, uri = auth.security().begin()
    except SecondStepError as e:
        return _security_page(request, user, 400, error=str(e))
    auth.log_event(f"second step: new authenticator secret made user={user.username!r}")
    return _security_page(request, user, enrol={"secret": secret, "uri": uri, "qr": qr_data_uri(uri)})


@router.post("/account/security/confirm", response_class=HTMLResponse)
def security_confirm(request: Request, code: str = Form("")):
    user = _security_user(request)
    if user is None:
        return _to_login()
    try:
        codes = auth.security().confirm(code[:MAX_FIELD])
    except SecondStepError as e:
        return _security_page(request, user, 400, error=str(e))
    if codes is None:
        return _security_page(request, user, 400,
                              error="That code is not right. Check the time on your phone and start again.")
    auth.log_event(f"second step turned on user={user.username!r} client={client(request)[0]}")
    return _security_page(request, user, codes=codes)


@router.post("/account/security/cancel")
def security_cancel(request: Request):
    if _security_user(request) is None:
        return _to_login()
    auth.security().cancel()
    return RedirectResponse(SECURITY_PAGE, status_code=303)


@router.post("/account/security/off", response_class=HTMLResponse)
def security_off(request: Request, password: str = Form(""), code: str = Form("")):
    user = _security_user(request)
    if user is None:
        return _to_login()
    err = auth.confirm_owner(user.user_id, client(request)[0], password[:MAX_FIELD], code[:MAX_FIELD])
    if err:
        return _security_page(request, user, 400, error=err)
    try:
        auth.security().turn_off()
    except SecondStepError as e:  # while single sign-on is linked: unlink first (S-2FA-3)
        return _security_page(request, user, 400, error=str(e))
    auth.log_event(f"second step turned off user={user.username!r} client={client(request)[0]}")
    return RedirectResponse(SECURITY_PAGE + "?msg=" + quote("The second step is off."), status_code=303)


@router.post("/account/security/backup", response_class=HTMLResponse)
def security_backup(request: Request, password: str = Form(""), code: str = Form("")):
    user = _security_user(request)
    if user is None:
        return _to_login()
    err = auth.confirm_owner(user.user_id, client(request)[0], password[:MAX_FIELD], code[:MAX_FIELD])
    if err:
        return _security_page(request, user, 400, error=err)
    try:
        codes = auth.security().new_backup_codes()
    except SecondStepError as e:
        return _security_page(request, user, 400, error=str(e))
    auth.log_event(f"new backup codes made user={user.username!r} client={client(request)[0]}")
    return _security_page(request, user, codes=codes)


@router.post("/account/security/link", response_class=HTMLResponse)
def security_link(request: Request, password: str = Form(""), code: str = Form("")):
    """Hand bind (S-OIDC-8): a password session, the password and a current authenticator code."""
    user = _security_user(request)
    if user is None:
        return _to_login()
    _sso_on()
    if not _password_session(request):
        return _security_page(request, user, 403, error="Sign in with your password to link single sign-on.")
    if not auth.security().is_on():
        return _security_page(request, user, 400, error="Turn the second step on first.")
    err = auth.confirm_owner(user.user_id, client(request)[0], password[:MAX_FIELD], code[:MAX_FIELD],
                             backup_ok=False)
    if err:
        return _security_page(request, user, 400, error=err)
    auth.two().grant_link(hash_token(request.cookies.get(COOKIE, "")))
    return _security_page(request, user, link_ready=True)


@router.post("/account/security/unlink", response_class=HTMLResponse)
def security_unlink(request: Request, password: str = Form(""), code: str = Form("")):
    user = _security_user(request)
    if user is None:
        return _to_login()
    err = auth.confirm_owner(user.user_id, client(request)[0], password[:MAX_FIELD], code[:MAX_FIELD],
                             backup_ok=False)
    if err:
        return _security_page(request, user, 400, error=err)
    auth.security().unbind()
    auth.log_event(f"single sign-on link removed by hand user={user.username!r} client={client(request)[0]}")
    return RedirectResponse(SECURITY_PAGE + "?msg=" + quote("Single sign-on is no longer linked."),
                            status_code=303)
