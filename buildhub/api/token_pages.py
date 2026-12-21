"""Account > API tokens (S-TOK-1) and the old environment token's "make a new token" button (S-TOK-2).

Only a signed-in admin reaches these pages, with a session (an API token never opens ``/account/*``). Every
POST passes the cross-site check. A new token is shown once, in the answer that makes it."""

from __future__ import annotations

from urllib.parse import quote

from fastapi import APIRouter, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse

from .. import auth, tokens
from .security import COOKIE, require_write_allowed, signed_in
from .signin import MAX_FIELD, _msg, _page

router = APIRouter()
PAGE = "/account/tokens"


def _admin(request: Request, write: bool):
    if write:
        require_write_allowed(request)
    user = signed_in(request)
    if user is None:
        return None, RedirectResponse("/login?next=" + quote(PAGE, safe=""), status_code=303)
    if user.role != "admin":
        return None, _tokens_page(request, user, 403, error="Only an admin can make API tokens.", rows=[])
    return user, None


def _tokens_page(request: Request, user, status: int = 200, **ctx) -> HTMLResponse:
    ctx.setdefault("rows", tokens.list_tokens(user.user_id))
    ctx.setdefault("msg", _msg(request))
    return _page(request, "account_tokens.html", status, user=user, scopes=tokens.SCOPES, prefix=tokens.PREFIX,
                 legacy_set=tokens.legacy_set(), legacy_active=tokens.legacy_active(), legacy_var=tokens.LEGACY_VAR,
                 cutoff=tokens.cutoff_text(), **ctx)


@router.get(PAGE, response_class=HTMLResponse)
def tokens_form(request: Request):
    user, redirect = _admin(request, write=False)
    return redirect or _tokens_page(request, user)


@router.post(PAGE + "/new", response_class=HTMLResponse)
def tokens_new(request: Request, name: str = Form(""), scope: str = Form("read")):
    user, redirect = _admin(request, write=True)
    if redirect is not None:
        return redirect
    if scope not in tokens.SCOPES:
        return _tokens_page(request, user, 400, error="Choose read or full access.")
    token = tokens.make_token(user.user_id, name[:MAX_FIELD], scope)
    auth.log_event(f"API token made name={name.strip()[:tokens.MAX_NAME]!r} scope={scope} user={user.username!r}")
    return _tokens_page(request, user, new_token=token, new_scope=scope)


@router.post(PAGE + "/legacy", response_class=HTMLResponse)
def tokens_replace_legacy(request: Request):
    """"Make a new token" for the old BUILDHUB_ADMIN_TOKEN: a full-access token. The old token stays until the
    cut-off date, so scripts can be changed one by one (S-TOK-2)."""
    user, redirect = _admin(request, write=True)
    if redirect is not None:
        return redirect
    if not tokens.legacy_active():
        return _tokens_page(request, user, 400, error="There is no old token to replace.")
    token = tokens.make_token(user.user_id, "replaces " + tokens.LEGACY_VAR, "full")
    auth.log_event(f"API token made for the old {tokens.LEGACY_VAR} user={user.username!r}")
    return _tokens_page(request, user, new_token=token, new_scope="full")


@router.post(PAGE + "/revoke")
def tokens_revoke(request: Request, token_id: int = Form(0)):
    user, redirect = _admin(request, write=True)
    if redirect is not None:
        return redirect
    name = tokens.revoke(user.user_id, token_id)
    if name is None:
        return RedirectResponse(PAGE + "?msg=" + quote("No such token."), status_code=303)
    auth.log_event(f"API token revoked name={name!r} user={user.username!r}")
    return RedirectResponse(PAGE + "?msg=" + quote(f"Token \u201c{name}\u201d is revoked."), status_code=303)
