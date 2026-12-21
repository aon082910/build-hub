"""Accounts, passwords, sessions and the first-login setup code.

Build-Hub follows the AoN Sign-In Spec 2.0.1 through the vendored ``aon_signin``
module. Rule IDs (S-SETUP-2, S-PASS-1, ...) point at that spec.

This file holds the storage side and has no FastAPI in it, so the CLI
(``reset-password``) and the web routes share one implementation. The HTTP side
(cookies, redirects, CSRF) is in ``buildhub/api/security.py``.

Settings, read from the environment on every call so tests can change them:

``AUTH_USERNAME``     name of the first account (default ``aon0829``, S-ACCT-1)
``TRUSTED_PROXIES``   comma list of proxy IPs or CIDRs (default empty, S-NET-1)
``CORS_ORIGINS``      comma list of extra origins allowed to send writes (S-CSRF-1)
``OIDC_*``            single sign-on, off until issuer, client ID and redirect URL are set

The optional second step (authenticator app, backup codes) and single sign-on are in
``aon_signin/one_account.py``; their state is the ``users.security`` column. The authenticator secret is
sealed with the key file ``signin.key`` next to the database (S-2FA-2).
"""

from __future__ import annotations

import datetime as dt
import functools
import os
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional

from sqlalchemy import delete, select, update
from sqlalchemy.orm import Session

from .aon_signin import (
    SESSION_MAX_AGE,
    Limiter,
    Proxies,
    SetupCode,
    check_policy,
    hash_password,
    hash_token,
    new_token,
    verify,
    verify_dummy,
)
from .config import config_dir, get_settings
from .db.models import AuthSession, User, utcnow
from .db.session import session_scope
from .aon_signin.one_account import Security, SignIn2
from .aon_signin.seal import Sealer
from .aon_signin.sso import SSO, SSOSettings

DEFAULT_USERNAME = "aon0829"


# ------------------------------------------------------------------ settings


def auth_username() -> str:
    return os.environ.get("AUTH_USERNAME", "").strip() or DEFAULT_USERNAME


@functools.lru_cache(maxsize=8)
def _parse_proxies(raw: str) -> Proxies:
    proxies, bad = Proxies.parse(raw)
    for entry in bad:
        log_event(f"TRUSTED_PROXIES: ignored entry that is not an IP or CIDR: {entry!r}")
    return proxies


def proxies() -> Proxies:
    return _parse_proxies(os.environ.get("TRUSTED_PROXIES", ""))


def cors_origins() -> list[str]:
    raw = os.environ.get("CORS_ORIGINS", "")
    return [o.strip() for o in raw.split(",") if o.strip()]


# ------------------------------------------------------------------- logging


def log_event(message: str) -> None:
    """Sign-in log line (S-LOG-1). Printed, not logged: under uvicorn the app's own
    loggers have no handler, and these lines must reach ``docker logs``. Never pass
    a password, token, cookie or used setup code here."""
    ts = dt.datetime.now(dt.timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")
    print(f"[auth] {ts} {message}", file=sys.stderr, flush=True)


def _announce(code: str) -> None:
    """Print a new setup code to the log only (S-SETUP-3). Never on a web page."""
    name = auth_username()
    bar = "=" * 64
    print(
        f"\n{bar}\n"
        f"  Build-Hub first login\n"
        f"  Username:   {name}\n"
        f"  Setup code: {code}\n"
        f"  Open /setup from your LAN, enter the code and choose a password.\n"
        f"{bar}\n",
        file=sys.stderr,
        flush=True,
    )


# One code per server process, held in memory only (S-SETUP-7). No code is made
# until ensure_setup() finds the first account without a password.
SETUP = SetupCode(_announce, start=False)

# Failed sign-in and setup tries per client address + username (S-RATE-1).
LIMITER = Limiter()


# ------------------------------------------- second step and single sign-on (aon_signin/one_account.py)

APP_NAME = "Build-Hub"
_TWO: Optional[SignIn2] = None
_SSO: tuple[Optional[SSOSettings], Any] = (None, None)


def key_file() -> Path:
    """The key that seals authenticator secrets (S-2FA-2): ``signin.key`` beside the SQLite
    database (``/config/db`` in Docker), else in the config folder. Back it up with the database."""
    url = get_settings().db_url
    if url.startswith("sqlite:///") and url != "sqlite:///:memory:":
        return Path(url[len("sqlite:///"):]).parent / "signin.key"
    return config_dir() / "signin.key"


class _UserStore:
    """one_account.Store for the users.security column: load, and compare-and-swap (S-2FA-1)."""

    def __init__(self, username: str) -> None:
        self.username = username

    def load(self) -> Optional[str]:
        with session_scope() as s:
            return s.scalar(select(User.security).where(User.username == self.username))

    def swap(self, old: Optional[str], new: Optional[str]) -> bool:
        same = User.security.is_(None) if old is None else User.security == old
        with session_scope() as s:
            return s.execute(update(User).where(User.username == self.username, same)
                             .values(security=new)).rowcount == 1


def configure_sso(settings: Optional[SSOSettings] = None, http: Any = None) -> None:
    """Use these SSO settings (default: OIDC_* from the environment) from the next request on.
    Also picks up a replaced LIMITER (tests)."""
    global _TWO, _SSO
    _SSO, _TWO = (settings, http), None


def two() -> SignIn2:
    """The second-step and SSO flow for the first account, built at first use."""
    global _TWO
    if _TWO is None:
        with session_scope() as s:
            ensure_first_user(s)
            u = first_user(s)
            name = u.username if u is not None else auth_username()
        security = Security(_UserStore(name), Sealer(key_file()), name, APP_NAME)
        settings, http = _SSO
        _TWO = SignIn2(security, LIMITER, SSO(settings or SSOSettings.from_env(os.environ), http),
                       log_event)
    return _TWO


def security() -> Security:
    return two().security


def sso_settings() -> SSOSettings:
    return two().sso.settings


def second_step_on(user_id: int) -> bool:
    """True when this account must give a code after its password (S-2FA-5)."""
    with session_scope() as s:
        u = s.get(User, user_id)
        name = u.username if u is not None else ""
    return name == security().account and security().is_on()


def confirm_owner(user_id: int, client: str, password: str, code: str,
                  backup_ok: bool = True) -> Optional[str]:
    """Password plus a current code (or a backup code when backup_ok) for a change to the second
    step or the SSO link. Returns an error message, or None when both are right. Wrong tries
    count in the limiter (S-2FA-3, S-2FA-4)."""
    from .aon_signin import limit_key

    with session_scope() as s:
        u = s.get(User, user_id)
        name, stored = (u.username, u.pass_hash or "") if u is not None else ("", "")
    key = limit_key(client, name)
    if LIMITER.blocked(key):
        return "Too many failed tries. Wait 15 minutes and try again."
    if name != security().account or not stored or not verify(password, stored)[0]:
        LIMITER.fail(key)
        log_event(f"security change refused user={name!r} client={client} reason=wrong-password")
        return "The password is wrong."
    if security().is_on():
        kind = security().check(code, backup_ok=backup_ok)
        if not kind:
            LIMITER.fail(key)
            log_event(f"security change refused user={name!r} client={client} reason=wrong-code")
            return ("That code is not right." if backup_ok
                    else "That authenticator code is not right (a backup code does not work here).")
        if kind == "backup code":
            log_event(f"backup code used user={name!r} client={client}")
    return None


# ------------------------------------------------------------------ accounts


def ensure_first_user(s: Session) -> None:
    """Create the first account (no password) when there are no users at all.

    An install that already has users keeps them: changing AUTH_USERNAME later
    does not add a second account."""
    if s.scalar(select(User.id).limit(1)) is None:
        s.add(User(username=auth_username(), pass_hash=None, role="admin", active=True))
        s.flush()


def first_user(s: Session) -> Optional[User]:
    """The account that the setup code and ``reset-password`` act on: the admin
    named AUTH_USERNAME, else the oldest admin."""
    u = s.scalar(select(User).where(User.username == auth_username(), User.role == "admin"))
    if u is None:
        u = s.scalar(select(User).where(User.role == "admin").order_by(User.id).limit(1))
    return u


def needs_claim(s: Session) -> bool:
    """True while the first account has no password. Read from storage on every
    call, never cached, so a ``reset-password`` run by another process is seen."""
    u = first_user(s)
    return u is not None and not u.pass_hash


def ensure_setup() -> bool:
    """If the first account is unclaimed, make sure a setup code is waiting and has
    been printed (S-SETUP-7). Call at start and on the sign-in, setup and health
    routes. Returns True while unclaimed."""
    with session_scope() as s:
        ensure_first_user(s)
        unclaimed = needs_claim(s)
    if unclaimed:
        SETUP.ensure()
    return unclaimed


# -------------------------------------------------------------------- claim


class ClaimError(Exception):
    """The setup code was right but the new password was refused or could not be
    saved. The code stays valid and the try is not counted (S-SETUP-9)."""


def claim(code: str, password: str, repeat: str) -> Optional[str]:
    """Claim the first account with the setup code.

    Returns the username on success and None for a wrong code (count that in the
    limiter). Raises ClaimError when the password is refused, and
    aon_signin.SetupBusyError when another claim is running (do not count either)."""
    claimed: dict[str, str] = {}

    def save() -> None:
        if password != repeat:
            raise ClaimError("The two passwords do not match.")
        reason = check_policy(password)
        if reason:
            raise ClaimError(f"Password refused: {reason}.")
        new_hash = hash_password(password)
        with session_scope() as s:
            u = first_user(s)
            if u is None:
                raise ClaimError("No account to claim.")
            # Conditional update: only an unclaimed account can be claimed.
            res = s.execute(
                update(User)
                .where(User.id == u.id, User.pass_hash.is_(None))
                .values(pass_hash=new_hash, updated_at=utcnow())
            )
            if res.rowcount != 1:
                raise ClaimError("This account already has a password. Sign in instead.")
            claimed["username"] = u.username

    if not SETUP.use(code, save):
        return None
    return claimed["username"]


# ---------------------------------------------------------------- passwords


def authenticate(username: str, password: str) -> Optional[int]:
    """Check a username and password. Returns the user id, or None.

    Unknown users cost the same time as known ones (S-PASS-5). Older hash formats
    and weak argon2id settings are replaced after a good sign-in (S-PASS-3)."""
    with session_scope() as s:
        u = s.scalar(select(User).where(User.username == username.strip()))
        if u is None or not u.active or not u.pass_hash:
            verify_dummy(password)
            return None
        ok, rehash = verify(password, u.pass_hash)
        if not ok:
            return None
        if rehash:
            u.pass_hash = hash_password(password)
        return u.id


def change_password(user_id: int, current: str, new: str, repeat: str,
                    keep_token: str) -> Optional[str]:
    """Change a password. Returns None on success, else a reason to show.

    Ends every other session of the user (S-SESS-4); the one that made the change stays."""
    if new != repeat:
        return "The two new passwords do not match."
    reason = check_policy(new)
    if reason:
        return f"Password refused: {reason}."
    with session_scope() as s:
        u = s.get(User, user_id)
        if u is None or not u.pass_hash:
            return "Account not found."
        ok, _ = verify(current, u.pass_hash)
        if not ok:
            return "The current password is wrong."
        u.pass_hash = hash_password(new)
        keep = hash_token(keep_token) if keep_token else ""
        s.execute(delete(AuthSession).where(AuthSession.user_id == user_id,
                                            AuthSession.token_hash != keep))
    return None


def reset_password() -> Optional[str]:
    """Clear the first account's password and end all its sessions (S-SETUP-7).

    Run on the machine (``buildhub reset-password``). The running server notices the
    cleared password on its next sign-in, setup or health request and prints a new
    setup code to its log. Returns the username, or None if there is no account."""
    with session_scope() as s:
        ensure_first_user(s)
        u = first_user(s)
        if u is None:
            return None
        u.pass_hash = None
        u.security = None  # the second step and the SSO link go too (S-SETUP-7)
        s.execute(delete(AuthSession).where(AuthSession.user_id == u.id))
        return u.username


# ----------------------------------------------------------------- sessions


@dataclass(frozen=True)
class SignedIn:
    user_id: int
    username: str
    role: str
    method: str = "password"  # how the session was made: "password" or "sso" (S-OIDC-8)


def create_session(user_id: int, method: str = "password") -> str:
    """Start a session and return the cookie token. A new token every sign-in (S-SESS-5);
    only its SHA-256 is stored (S-SESS-3). Only a password session may link SSO (S-OIDC-8)."""
    token = new_token()
    now = utcnow()
    with session_scope() as s:
        # Drop this user's expired sessions while we are here.
        s.execute(delete(AuthSession).where(AuthSession.user_id == user_id,
                                            AuthSession.expires_at < now))
        s.add(AuthSession(user_id=user_id, token_hash=hash_token(token), created_at=now,
                          last_seen_at=now, method=method,
                          expires_at=now + dt.timedelta(seconds=SESSION_MAX_AGE)))
    return token


def resolve_session(token: str) -> Optional[SignedIn]:
    """The signed-in user for a cookie token, or None if unknown, expired or inactive."""
    if not token or len(token) > 128:
        return None
    now = utcnow()
    with session_scope() as s:
        row = s.scalar(select(AuthSession).where(AuthSession.token_hash == hash_token(token)))
        if row is None:
            return None
        if row.expires_at <= now:
            s.delete(row)
            return None
        u = s.get(User, row.user_id)
        if u is None or not u.active or not u.pass_hash:
            s.delete(row)
            return None
        if (now - row.last_seen_at).total_seconds() > 300:
            row.last_seen_at = now
        return SignedIn(u.id, u.username, u.role, row.method or "password")


def end_session(token: str) -> None:
    if not token:
        return
    with session_scope() as s:
        s.execute(delete(AuthSession).where(AuthSession.token_hash == hash_token(token)))
