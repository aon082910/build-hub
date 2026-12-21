"""API tokens for scripts (AoN Sign-In S-TOK-1) and the old ``BUILDHUB_ADMIN_TOKEN`` (S-TOK-2).

New tokens are made on Account > API tokens by a signed-in admin. They are random (32 bytes), start with
``bh_``, are stored as SHA-256 only, have a name and a scope, show their last use, and are revoked there. A token
is shown once, when it is made. Scope ``read`` opens GET, HEAD and OPTIONS; scope ``full`` opens the routes the
old environment token opened (writes included). Neither opens ``/account/*``. Send it as
``Authorization: Bearer bh_...``.

The old ``BUILDHUB_ADMIN_TOKEN`` (environment variable, full access, Bearer or Basic password) keeps working
until ``LEGACY_CUTOFF`` (00:00 UTC) and is refused after it, also when the variable is still set. Until then it is
compared in constant time, a warning names the variable and the date (never the value) at every start and when the
token is used (at most once a day), and the token page lists it with a "make a new token" button. No setting moves
the date.
"""

from __future__ import annotations

import datetime as dt
import hmac
import os
from dataclasses import dataclass
from typing import Callable, Optional

from sqlalchemy import select, update

from .aon_signin import hash_token, new_token
from .db.models import ApiToken, User, utcnow
from .db.session import session_scope

PREFIX = "bh_"
SCOPES = ("read", "full")
MAX_NAME = 64
LEGACY_VAR = "BUILDHUB_ADMIN_TOKEN"
# S-TOK-2: a fixed date in the code, the same for every install. Announced in the release notes of this release
# and the next one before it takes effect.
LEGACY_CUTOFF = dt.datetime(2027, 4, 1, tzinfo=dt.timezone.utc)
LAST_USED_EVERY = dt.timedelta(minutes=1)  # last_used_at is written at most this often per token


def now() -> dt.datetime:
    """The clock for the cut-off. Tests replace it."""
    return dt.datetime.now(dt.timezone.utc)


# ----------------------------------------------------------------------------------------- new tokens


@dataclass(frozen=True)
class TokenInfo:
    id: int
    user_id: int
    name: str
    scope: str


def make_token(user_id: int, name: str, scope: str) -> str:
    """Make a token and return it. The only time it exists in readable form."""
    name = " ".join((name or "").split())[:MAX_NAME] or "script"
    if scope not in SCOPES:
        raise ValueError("unknown scope")
    token = new_token(PREFIX)
    with session_scope() as s:
        s.add(ApiToken(user_id=user_id, name=name, token_hash=hash_token(token), scope=scope))
    return token


def lookup(token: str) -> Optional[TokenInfo]:
    """The token's record, or None for an unknown, revoked or too long token, or one whose account is gone,
    inactive or not an admin. Writes last_used_at at most once a minute."""
    if not token.startswith(PREFIX) or len(token) > 128:
        return None
    t = utcnow()
    with session_scope() as s:
        row = s.scalar(select(ApiToken).where(ApiToken.token_hash == hash_token(token)))
        if row is None:
            return None
        u = s.get(User, row.user_id)
        if u is None or not u.active or not u.pass_hash or u.role != "admin":
            return None
        if row.last_used_at is None or t - row.last_used_at >= LAST_USED_EVERY:
            s.execute(update(ApiToken).where(ApiToken.id == row.id).values(last_used_at=t))
        return TokenInfo(row.id, row.user_id, row.name, row.scope)


def list_tokens(user_id: int) -> list[ApiToken]:
    with session_scope() as s:
        return list(s.scalars(select(ApiToken).where(ApiToken.user_id == user_id).order_by(ApiToken.id)))


def revoke(user_id: int, token_id: int) -> Optional[str]:
    """Delete the token. Returns its name, or None if the account has no such token."""
    with session_scope() as s:
        row = s.get(ApiToken, token_id)
        if row is None or row.user_id != user_id:
            return None
        name = row.name
        s.delete(row)
        return name


# --------------------------------------------------------------------------- the old environment token


def legacy_value() -> str:
    return os.environ.get(LEGACY_VAR, "").strip()


def legacy_set() -> bool:
    return bool(legacy_value())


def legacy_active(at: Optional[dt.datetime] = None) -> bool:
    """True while the old token still works: the variable is set and the cut-off has not come."""
    return legacy_set() and (at or now()) < LEGACY_CUTOFF


def cutoff_text() -> str:
    return LEGACY_CUTOFF.strftime("%Y-%m-%d")


def legacy_matches(supplied: str) -> bool:
    """Constant-time compare with the old token; False from the cut-off on."""
    if not supplied or not legacy_active():
        return False
    return hmac.compare_digest(supplied.encode("utf-8"), legacy_value().encode("utf-8"))


_warned_on: Optional[dt.date] = None


def warn_legacy_start(log: Callable[[str], None]) -> None:
    """At every start (S-TOK-2). Names the variable and the date, never the value."""
    if not legacy_set():
        return
    if legacy_active():
        log(f"{LEGACY_VAR} is an old token and stops working on {cutoff_text()}. Make an API token on "
            "Account > API tokens and change your scripts before then.")
    else:
        log(f"{LEGACY_VAR} has had no effect since {cutoff_text()} and can be removed from the container.")


def warn_legacy_used(log: Callable[[str], None]) -> None:
    """When the old token is used: at most once a day."""
    global _warned_on
    today = now().date()
    if _warned_on == today:
        return
    _warned_on = today
    log(f"{LEGACY_VAR} was used. It is an old token and stops working on {cutoff_text()}: make an API token "
        "on Account > API tokens.")
