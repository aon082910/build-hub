"""Sign-in helpers for TestClient suites (no test_ prefix, so the CI loop skips it).

Every page needs a signed-in session (AoN Sign-In Spec 2.0.1). ``signed_in(app)``
makes a TestClient that looks like a browser on a plain-HTTP LAN address:

* peer 192.168.1.50 -- TestClient's default peer "testclient" is not an IP;
* ``Origin: http://testserver`` and no ``Sec-Fetch-Site`` -- a browser sends Sec-Fetch-Site
  only to secure origins (HTTPS or localhost), so on ``http://aon-server.local`` the real
  Origin is all the app gets (S-CSRF-6); a form post with neither is refused (S-CSRF-2);
* a session cookie for the first account, made the same way /login makes one.
"""

from __future__ import annotations

import secrets

from fastapi.testclient import TestClient

TEST_PEER = ("192.168.1.50", 50000)
BROWSER_HEADERS = {"Origin": "http://testserver"}


def ensure_password() -> int:
    """Give the first account a password if it has none; return its id."""
    from buildhub.aon_signin import hash_password
    from buildhub.auth import ensure_first_user, first_user
    from buildhub.db.session import init_db, session_scope

    init_db()
    with session_scope() as s:
        ensure_first_user(s)
        u = first_user(s)
        if not u.pass_hash:
            u.pass_hash = hash_password(secrets.token_urlsafe(16))
        return u.id


def signed_in(app, **kw) -> TestClient:
    """A TestClient on the LAN with the app's own Origin (no Sec-Fetch-Site) and a session cookie."""
    from buildhub import auth
    from buildhub.api.security import COOKIE

    headers = {**BROWSER_HEADERS, **kw.pop("headers", {})}
    c = TestClient(app, client=kw.pop("client", TEST_PEER), headers=headers, **kw)
    c.cookies.set(COOKIE, auth.create_session(ensure_password()))
    return c
