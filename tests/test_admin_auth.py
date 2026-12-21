"""Sign-in and admin access control (AoN Sign-In Spec 2.0.1).

The admin routes mutate the catalog permanently (merging products, recording
rejections, importing). These tests pin who may reach them:

* every page needs a sign-in, except /login, /setup, /logout, /healthz and /static/;
* first login needs the setup code from the log, a local client and a good password;
* being local is never enough on its own (a tunnel on the same host looks local);
* browser writes pass the spec's cross-site check;
* BUILDHUB_ADMIN_TOKEN keeps working for scripts;
* reset-password clears the password and the server logs a new code.
"""

from __future__ import annotations

import base64
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

_TMP = Path(tempfile.mkdtemp(prefix="buildhub_auth_"))
os.environ["BUILDHUB_DB_URL"] = f"sqlite:///{(_TMP / 't.db').as_posix()}"
os.environ["BUILDHUB_MEDIA_DIR"] = str(_TMP / "media")
os.environ.pop("BUILDHUB_ADMIN_TOKEN", None)
os.environ.pop("AUTH_USERNAME", None)
os.environ.pop("TRUSTED_PROXIES", None)
os.environ.pop("CORS_ORIGINS", None)

import bcrypt  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import select  # noqa: E402

from buildhub import auth  # noqa: E402
from buildhub.api.main import app  # noqa: E402
from buildhub.db.models import AuthSession, User  # noqa: E402
from buildhub.db.session import session_scope  # noqa: E402

# S-TOK-2: the old BUILDHUB_ADMIN_TOKEN works only before its cut-off date. Pin the clock to a day before it, so
# these checks do not start to fail on that date (tests/test_api_tokens.py tests the cut-off itself).
import datetime as _dt  # noqa: E402
from buildhub import tokens as _tokens  # noqa: E402

_tokens.now = lambda: _dt.datetime(2026, 12, 21, tzinfo=_dt.timezone.utc)

FAILS: list[str] = []
PASSWORD = "correct horse battery"
NEW_PASSWORD = "another long passphrase"

# The setup code reaches tests only through the announce callback (S-SETUP-8).
CODES: list[str] = []
_print_code = auth.SETUP.announce
auth.SETUP.announce = lambda code: (CODES.append(code), _print_code(code))

SAME = {"Origin": "http://testserver"}   # a plain-HTTP LAN browser: real Origin, no Sec-Fetch-Site (S-CSRF-6)
HTML = {"Accept": "text/html"}


def check(label, got, want):
    ok = got == want
    print(f"  {'ok  ' if ok else 'FAIL'}  {label}" + ("" if ok else f"  (got {got!r}, want {want!r})"))
    if not ok:
        FAILS.append(label)


def basic(token: str) -> dict:
    raw = base64.b64encode(f"admin:{token}".encode()).decode()
    return {"Authorization": f"Basic {raw}"}


def local(n: int = 51000, ip: str = "192.168.1.50") -> TestClient:
    """A client on the LAN. TestClient's default peer ("testclient") is not an IP."""
    return TestClient(app, raise_server_exceptions=False, client=(ip, n),
                      follow_redirects=False)


def remote(n: int = 52000) -> TestClient:
    return TestClient(app, raise_server_exceptions=False, client=("203.0.113.9", n),
                      follow_redirects=False)


def user_row() -> User:
    with session_scope() as s:
        return s.scalar(select(User).where(User.username == "aon0829"))


def setup_post(c: TestClient, code: str, pw: str = PASSWORD, repeat: str | None = None, headers=None):
    return c.post("/setup", data={"code": code, "password": pw, "repeat": pw if repeat is None else repeat},
                  headers=SAME if headers is None else headers)


def run() -> int:
    with local() as c:
        print("\nfresh install")
        u = user_row()
        check("first account is aon0829", u is not None and u.username, "aon0829")
        check("with no password", u.pass_hash, None)
        check("setup code printed at start", len(CODES), 1)
        code = CODES[-1]
        check("code looks like XXXX-XXXX-XXXX-XXXX", len(code) == 19 and code.count("-") == 3, True)

        print("\nnot signed in")
        r = c.get("/admin", headers=HTML)
        check("browser GET /admin goes to /setup while unclaimed", (r.status_code, r.headers.get("location")),
              (303, "/setup"))
        r = c.get("/admin")
        check("script GET /admin is 401", r.status_code, 401)
        check("no Basic challenge (no browser dialog)", "www-authenticate" in r.headers, False)
        r = c.get("/", headers=HTML)
        check("home page sends a browser to /setup while unclaimed", (r.status_code, r.headers.get("location")),
              (303, "/setup"))
        check("API needs sign-in (401)", c.get("/api/stats").status_code, 401)
        check("search needs sign-in", c.get("/search?q=esp32").status_code, 401)
        check("CSV export needs sign-in", c.get("/export/products.csv").status_code, 401)
        check("media needs sign-in", c.get("/media/x.jpg").status_code, 401)
        check("bulk pricing POST needs sign-in", c.post("/api/bom", json={"items": []}).status_code, 401)
        check("static files open", c.get("/static/app.css").status_code, 200)
        check("health check open", c.get("/healthz").status_code, 200)
        check("review POST unauthenticated -> 401",
              c.post("/admin/review/1/reject", headers=SAME).status_code, 401)
        check("AI draft unauthenticated -> 401",
              c.post("/bom/generate", data={"description": "x"}, headers=SAME).status_code, 401)
        r = c.get("/login")
        check("/login sends to /setup while unclaimed", r.headers.get("location"), "/setup")

        print("\nfirst login is local only")
        with remote() as rc:
            r = rc.get("/setup")
            check("remote GET /setup refused", r.status_code, 403)
            check("page never shows the code", code in r.text, False)
            check("remote POST with the right code refused", setup_post(rc, code).status_code, 403)
        r = c.get("/setup", headers={"Cf-Connecting-IP": "198.51.100.7"})
        check("LAN peer with a tunnel header is not local", r.status_code, 403)
        with TestClient(app, raise_server_exceptions=False, client=("127.0.0.1", 50001),
                        follow_redirects=False) as lo:
            r = lo.post("/setup", data={"code": code, "password": PASSWORD, "repeat": PASSWORD},
                        headers={**SAME, "X-Forwarded-For": "198.51.100.7"})
            check("127.0.0.1 with X-Forwarded-For (cloudflared) is not local", r.status_code, 403)
        r = c.get("/setup")
        check("LAN GET /setup served", r.status_code, 200)
        check("and never shows the code", code in r.text, False)

        print("\nclaim")
        r = setup_post(c, "0000-0000-0000-0000")
        check("wrong code -> 401", r.status_code, 401)
        r = setup_post(c, code, pw="short")
        check("short password refused (400)", r.status_code, 400)
        r = setup_post(c, code, repeat="something else entirely")
        check("mismatched repeat refused (400)", r.status_code, 400)
        r = setup_post(c, code, headers={"Origin": "https://evil.example", "Sec-Fetch-Site": "cross-site"})
        check("cross-site claim refused (403)", r.status_code, 403)
        r = setup_post(c, code, headers={})
        check("form with no browser headers refused (S-CSRF-2)", r.status_code, 403)
        check("code still valid after refused passwords", auth.SETUP.active, True)
        check("no new code announced yet", len(CODES), 1)
        r = setup_post(c, code.lower())
        check("right code (any case) claims -> 303 /", (r.status_code, r.headers.get("location")),
              (303, "/"))
        cookie = r.headers.get("set-cookie", "")
        check("cookie is HttpOnly", "httponly" in cookie.lower(), True)
        check("cookie is SameSite=Lax", "samesite=lax" in cookie.lower(), True)
        check("cookie Path=/", "path=/" in cookie.lower(), True)
        check("no Secure on plain http", "secure" in cookie.lower(), False)
        check("password stored as argon2id", user_row().pass_hash.startswith("$argon2id$v=19$m=19456,t=2,p=1$"), True)
        token = c.cookies.get("buildhub_session")
        with session_scope() as s:
            stored = s.scalars(select(AuthSession.token_hash)).all()
        check("session stored as SHA-256, never the token",
              (len(stored), token in stored, len(stored[0]) if stored else 0), (1, False, 64))
        check("code used up", auth.SETUP.active, False)
        check("/setup now sends to /login", c.get("/setup").headers.get("location"), "/login")

        print("\nsigned in")
        check("GET /admin -> 200", c.get("/admin").status_code, 200)
        check("home -> 200", c.get("/").status_code, 200)
        check("API -> 200", c.get("/api/stats").status_code, 200)
        r = c.post("/api/bom", json={"items": [["x", 1]]})
        check("JSON write without browser headers passes (S-CSRF-2)", r.status_code, 200)
        r = c.get("/login?next=/search", headers=HTML)
        check("/login when signed in goes to next", r.headers.get("location"), "/search")
        r = c.post("/admin/unblock/999999/999999", headers=SAME)
        check("same-origin form write passes", r.status_code in (303, 404), True)
        r = c.post("/admin/unblock/999999/999999", headers={"Origin": "null", "Sec-Fetch-Site": "same-origin"})
        check("Origin null + same-origin passes (S-CSRF-6)", r.status_code in (303, 404), True)
        r = c.post("/admin/unblock/999999/999999", headers={"Origin": "null"})
        check("Origin null alone -> 403", r.status_code, 403)
        for path in ("/", "/admin", "/login"):
            check(f"Referrer-Policy same-origin on {path} (S-CSRF-6)",
                  c.get(path, headers=HTML, follow_redirects=False).headers.get("referrer-policy"), "same-origin")
        r = c.post("/admin/unblock/999999/999999", headers={"Origin": "https://evil.example"})
        check("foreign Origin -> 403", r.status_code, 403)
        r = c.post("/admin/unblock/999999/999999", headers={"Sec-Fetch-Site": "same-site"})
        check("Sec-Fetch-Site same-site -> 403 (S-CSRF-4)", r.status_code, 403)
        r = c.post("/admin/unblock/999999/999999")
        check("no Origin, no Sec-Fetch-Site, form -> 403 (S-CSRF-2)", r.status_code, 403)
        r = c.post("/admin/unblock/999999/999999", headers={"X-AoN-Request": "1"})
        check("X-AoN-Request: 1 passes", r.status_code in (303, 404), True)

        print("\nsign out")
        r = c.post("/logout", headers=SAME)
        check("logout -> 303", r.status_code, 303)
        with session_scope() as s:
            check("session row deleted", len(s.scalars(select(AuthSession)).all()), 0)
        c.cookies.clear()
        check("old cookie no longer works", c.get("/admin").status_code, 401)
        r = c.get("/admin?tab=x", headers=HTML)
        check("browser GET /admin now goes to /login with next", (r.status_code, r.headers.get("location")),
              (303, "/login?next=%2Fadmin%3Ftab%3Dx"))

    print("\nsign in")
    with local(51100) as c:
        r = c.post("/login", data={"username": "aon0829", "password": "wrong password!!"}, headers=SAME)
        check("wrong password -> 401", r.status_code, 401)
        r2 = c.post("/login", data={"username": "nobody", "password": "wrong password!!"}, headers=SAME)
        check("unknown user gets the same answer (S-RATE-3)",
              (r2.status_code, "Wrong username or password." in r2.text), (401, True))
        r = c.post("/login", data={"username": "aon0829", "password": PASSWORD, "next": "//evil.example"},
                   headers=SAME)
        check("right password -> 303, off-site next ignored", (r.status_code, r.headers.get("location")),
              (303, "/"))
        check("then /admin -> 200", c.get("/admin").status_code, 200)

    print("\nrate limit (10 failures in 15 minutes)")
    with local(51200, ip="192.168.1.60") as c:
        codes = [c.post("/login", data={"username": "aon0829", "password": "wrong password!!"},
                        headers=SAME).status_code for _ in range(10)]
        check("ten wrong tries -> 401 each", set(codes), {401})
        r = c.post("/login", data={"username": "aon0829", "password": PASSWORD}, headers=SAME)
        check("eleventh try blocked even with the right password", r.status_code, 429)
    with TestClient(app, raise_server_exceptions=False, client=("192.168.1.61", 1),
                    follow_redirects=False) as other:
        r = other.post("/login", data={"username": "aon0829", "password": PASSWORD}, headers=SAME)
        check("other client address not blocked", r.status_code, 303)

    print("\nold hash is re-hashed on sign-in (S-PASS-3)")
    legacy = bcrypt.hashpw(PASSWORD.encode(), bcrypt.gensalt(rounds=4)).decode()
    with session_scope() as s:
        s.scalar(select(User).where(User.username == "aon0829")).pass_hash = legacy
    with local(51300) as c:
        r = c.post("/login", data={"username": "aon0829", "password": PASSWORD}, headers=SAME)
        check("bcrypt hash still signs in", r.status_code, 303)
        check("and is now argon2id", user_row().pass_hash.startswith("$argon2id$"), True)

    print("\npassword change ends other sessions")
    with local(51400) as a, local(51401) as b:
        for cl in (a, b):
            cl.post("/login", data={"username": "aon0829", "password": PASSWORD}, headers=SAME)
        r = a.post("/account", data={"current": PASSWORD, "password": NEW_PASSWORD, "repeat": NEW_PASSWORD},
                   headers=SAME)
        check("change -> 200", r.status_code, 200)
        check("this session kept", a.get("/admin").status_code, 200)
        check("other session ended", b.get("/admin").status_code, 401)

    print("\nmachine token (BUILDHUB_ADMIN_TOKEN)")
    os.environ["BUILDHUB_ADMIN_TOKEN"] = "s3cret-token-for-tests"
    with remote(52100) as rc:
        check("Bearer -> 200", rc.get("/admin", headers={"Authorization": "Bearer s3cret-token-for-tests"}).status_code, 200)
        check("Bearer on the API -> 200",
              rc.get("/api/stats", headers={"Authorization": "Bearer s3cret-token-for-tests"}).status_code, 200)
        check("Basic password -> 200", rc.get("/admin", headers=basic("s3cret-token-for-tests")).status_code, 200)
        check("wrong token -> 401", rc.get("/admin", headers=basic("wrong")).status_code, 401)
        r = rc.post("/admin/unblock/999999/999999", headers={"Authorization": "Bearer s3cret-token-for-tests"})
        check("script write with token, no browser headers passes", r.status_code in (303, 404), True)
        r = rc.post("/admin/unblock/999999/999999",
                    headers={**basic("s3cret-token-for-tests"), "Origin": "https://evil.example"})
        check("token write from a foreign page -> 403", r.status_code, 403)
    os.environ.pop("BUILDHUB_ADMIN_TOKEN", None)

    print("\nreset-password")
    with local(51500) as c:
        c.post("/login", data={"username": "aon0829", "password": NEW_PASSWORD}, headers=SAME)
        check("signed in before reset", c.get("/admin").status_code, 200)
        before = len(CODES)
        check("reset returns the account", auth.reset_password(), "aon0829")
        check("password cleared", user_row().pass_hash, None)
        check("sessions ended", c.get("/admin").status_code, 401)
        check("health check alone logs a new code", (c.get("/healthz").status_code, len(CODES)), (200, before + 1))
        c.get("/healthz")
        check("only once while it waits", len(CODES), before + 1)
        r = setup_post(c, CODES[-1])
        check("new code claims again", r.status_code, 303)
        check("signed in again", c.get("/admin").status_code, 200)

    print("\nserver ignores X-Forwarded-For at the uvicorn layer")
    import uvicorn
    from types import SimpleNamespace

    from buildhub import cli

    seen: dict = {}
    real_run = uvicorn.run
    uvicorn.run = lambda *a, **kw: seen.update(kw)
    try:
        cli.cmd_serve(SimpleNamespace(host="127.0.0.1", port=1, reload=False, with_scheduler=False))
    finally:
        uvicorn.run = real_run
    check("uvicorn.run(proxy_headers=False)", seen.get("proxy_headers"), False)

    print()
    print("=" * 62)
    if FAILS:
        print(f"{len(FAILS)} FAILURES")
        for f in FAILS:
            print("  - " + f)
        return 1
    print("sign-in and admin access control OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(run())
