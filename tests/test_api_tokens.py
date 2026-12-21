"""API tokens (AoN Sign-In S-TOK-1) and the old BUILDHUB_ADMIN_TOKEN until its cut-off date (S-TOK-2).

CI runs each tests/test_*.py as a script; this file hands itself to pytest (see the end).
"""

from __future__ import annotations

import base64
import datetime as dt
import os
import re
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))

_TMP = Path(os.environ.get("BUILDHUB_TOKENS_TMP") or tempfile.mkdtemp(prefix="buildhub_tokens_"))
os.environ["BUILDHUB_TOKENS_TMP"] = str(_TMP)
os.environ["BUILDHUB_DB_URL"] = f"sqlite:///{(_TMP / 't.db').as_posix()}"
os.environ["BUILDHUB_MEDIA_DIR"] = str(_TMP / "media")
for _k in ("BUILDHUB_ADMIN_TOKEN", "AUTH_USERNAME", "TRUSTED_PROXIES", "CORS_ORIGINS"):
    os.environ.pop(_k, None)
for _k in [k for k in os.environ if k.startswith("OIDC_")]:
    del os.environ[_k]

import pytest  # noqa: E402
from fastapi.testclient import TestClient  # noqa: E402
from sqlalchemy import select  # noqa: E402

from buildhub import auth, tokens  # noqa: E402
from buildhub.api.main import app  # noqa: E402
from buildhub.db.models import ApiToken  # noqa: E402
from buildhub.db.session import session_scope  # noqa: E402
from signin_helpers import TEST_PEER, signed_in  # noqa: E402

LEGACY = "legacy-env-token-for-tests"
BEFORE = dt.datetime(2027, 3, 31, 23, 59, tzinfo=dt.timezone.utc)
AFTER = dt.datetime(2027, 4, 1, 0, 0, tzinfo=dt.timezone.utc)
SAME = {"Origin": "http://testserver"}


@pytest.fixture(autouse=True)
def fresh(monkeypatch):
    signed_in(app)  # makes the account and its password
    with session_scope() as s:
        for row in s.scalars(select(ApiToken)).all():
            s.delete(row)
    monkeypatch.delenv("BUILDHUB_ADMIN_TOKEN", raising=False)
    monkeypatch.setattr(tokens, "now", lambda: BEFORE)
    monkeypatch.setattr(tokens, "_warned_on", None)
    logs: list[str] = []
    monkeypatch.setattr(auth, "log_event", lambda m: logs.append(m))
    return logs


@pytest.fixture
def logs(fresh):
    return fresh


def browser() -> TestClient:
    return signed_in(app, follow_redirects=False)


def script(port: int = 52000) -> TestClient:
    """A script on the LAN: no cookie, no browser headers."""
    return TestClient(app, client=("192.168.1.60", port), raise_server_exceptions=False, follow_redirects=False)


def make(c: TestClient, name="nightly", scope="read") -> str:
    r = c.post("/account/tokens/new", data={"name": name, "scope": scope})
    assert r.status_code == 200, r.text
    return re.search(r"<code class=\"break\">(bh_[A-Za-z0-9_-]{43})</code>", r.text).group(1)


def bearer(token: str) -> dict:
    return {"Authorization": f"Bearer {token}"}


def basic(password: str) -> dict:
    return {"Authorization": "Basic " + base64.b64encode(f"x:{password}".encode()).decode()}


def test_token_is_made_shown_once_and_stored_as_a_hash(logs):
    c = browser()
    page = c.get("/account/tokens")
    assert page.status_code == 200 and "No tokens yet" in page.text
    token = make(c, "nightly export", "read")
    assert token.startswith("bh_") and len(token) >= 46                # prefix + 32 random bytes
    again = c.get("/account/tokens")
    assert token not in again.text and "nightly export" in again.text and "never" in again.text
    with session_scope() as s:
        row = s.scalar(select(ApiToken))
        assert row.token_hash != token and len(row.token_hash) == 64 and token not in str(row.__dict__)
    assert not any(token in line for line in logs)                        # never in a log
    assert any("API token made" in line for line in logs)


def test_read_token_reads_but_never_writes_or_opens_the_account(logs):
    token = make(browser(), "reader", "read")
    s = script()
    assert s.get("/api/stats", headers=bearer(token)).status_code == 200
    assert s.get("/export/products.csv", headers=bearer(token)).status_code == 200
    r = s.post("/api/bom", json={"items": []}, headers=bearer(token))
    assert r.status_code == 403 and "read-only" in r.text
    r = s.post("/admin/unblock/1/2", headers=bearer(token))
    assert r.status_code == 403
    assert s.get("/account/tokens", headers=bearer(token)).status_code == 403
    assert s.get("/account", headers=bearer(token)).status_code == 403


def test_full_token_writes_but_not_the_account_pages(logs):
    token = make(browser(), "writer", "full")
    s = script()
    r = s.post("/admin/unblock/999999/999999", headers=bearer(token))
    assert r.status_code in (303, 404)                                     # reached the route (admin gate passed)
    assert s.post("/account/tokens/new", data={"name": "x", "scope": "full"}, headers=bearer(token)).status_code == 403
    # a token request that looks like a browser from another site is refused (S-CSRF-3)
    r = s.post("/admin/unblock/999999/999999", headers={**bearer(token), "Origin": "https://evil.example"})
    assert r.status_code == 403


def test_basic_auth_does_not_take_a_new_token(logs):
    token = make(browser(), "reader", "read")
    assert script().get("/api/stats", headers=basic(token)).status_code == 401


def test_unknown_and_revoked_tokens_are_refused(logs):
    c = browser()
    token = make(c, "short lived", "full")
    s = script()
    assert s.get("/api/stats", headers=bearer(token)).status_code == 200
    assert s.get("/api/stats", headers=bearer("bh_" + "A" * 43)).status_code == 401
    assert s.get("/api/stats", headers=bearer("A" * 43)).status_code == 401
    tid = tokens.list_tokens(_first_user_id())[0].id
    r = c.post("/account/tokens/revoke", data={"token_id": tid})
    assert r.status_code == 303
    assert s.get("/api/stats", headers=bearer(token)).status_code == 401
    assert "No tokens yet" in c.get("/account/tokens").text
    assert any("API token revoked" in line for line in logs)


def _first_user_id() -> int:
    with session_scope() as s:
        return auth.first_user(s).id


def test_last_used_is_shown(logs):
    c = browser()
    token = make(c, "watcher", "read")
    script().get("/api/stats", headers=bearer(token))
    assert tokens.list_tokens(_first_user_id())[0].last_used_at is not None
    assert "never" not in c.get("/account/tokens").text


def test_token_pages_need_an_admin_session(logs):
    assert script().get("/account/tokens").status_code == 401
    anon = TestClient(app, client=TEST_PEER, headers=SAME, follow_redirects=False)
    assert anon.post("/account/tokens/new", data={"name": "x", "scope": "read"}).status_code == 401


def test_cross_site_post_to_the_token_page_is_refused(logs):
    c = browser()
    r = c.post("/account/tokens/new", data={"name": "x", "scope": "full"}, headers={"Origin": "https://evil.example"})
    assert r.status_code == 403
    assert not tokens.list_tokens(_first_user_id())


# ---- the old BUILDHUB_ADMIN_TOKEN (S-TOK-2) -------------------------------------------------------------------

def test_old_token_works_before_the_cutoff_with_a_warning(monkeypatch, logs):
    monkeypatch.setenv("BUILDHUB_ADMIN_TOKEN", LEGACY)
    s = script()
    assert s.get("/api/stats", headers=bearer(LEGACY)).status_code == 200
    assert s.get("/api/stats", headers=basic(LEGACY)).status_code == 200
    assert s.get("/admin", headers=bearer(LEGACY)).status_code == 200
    assert s.get("/api/stats", headers=bearer("wrong")).status_code == 401
    warned = [m for m in logs if "BUILDHUB_ADMIN_TOKEN was used" in m]
    assert len(warned) == 1 and "2027-04-01" in warned[0]                  # at most once a day
    assert not any(LEGACY in m for m in logs)                              # never the value
    tokens.warn_legacy_start(logs.append)
    assert any("stops working on 2027-04-01" in m for m in logs)


def test_old_token_is_refused_from_the_cutoff_even_when_still_set(monkeypatch, logs):
    monkeypatch.setenv("BUILDHUB_ADMIN_TOKEN", LEGACY)
    s = script()
    assert s.get("/api/stats", headers=bearer(LEGACY)).status_code == 200
    monkeypatch.setattr(tokens, "now", lambda: AFTER)
    assert s.get("/api/stats", headers=bearer(LEGACY)).status_code == 401
    assert s.get("/admin", headers=basic(LEGACY)).status_code == 401
    tokens.warn_legacy_start(logs.append)
    assert any("no effect since 2027-04-01" in m and "can be removed" in m for m in logs)
    assert not any(LEGACY in m for m in logs)


def test_token_page_lists_the_old_token_and_makes_a_new_one(monkeypatch, logs):
    monkeypatch.setenv("BUILDHUB_ADMIN_TOKEN", LEGACY)
    c = browser()
    page = c.get("/account/tokens").text
    assert "BUILDHUB_ADMIN_TOKEN" in page and "old token, stops working on 2027-04-01" in page
    assert LEGACY not in page and "Make a new token" in page
    r = c.post("/account/tokens/legacy")
    new = re.search(r"<code class=\"break\">(bh_[A-Za-z0-9_-]{43})</code>", r.text).group(1)
    s = script()
    assert s.post("/admin/unblock/999999/999999", headers=bearer(new)).status_code in (303, 404)   # full access
    assert s.get("/api/stats", headers=bearer(LEGACY)).status_code == 200                           # old one stays
    assert "replaces BUILDHUB_ADMIN_TOKEN" in c.get("/account/tokens").text


def test_no_old_token_button_after_the_cutoff(monkeypatch, logs):
    monkeypatch.setenv("BUILDHUB_ADMIN_TOKEN", LEGACY)
    monkeypatch.setattr(tokens, "now", lambda: AFTER)
    c = browser()
    page = c.get("/account/tokens").text
    assert "no effect since 2027-04-01" in page and "Make a new token" not in page
    assert c.post("/account/tokens/legacy").status_code == 400


if __name__ == "__main__":
    sys.exit(pytest.main(["-q", "-p", "no:cacheprovider", __file__]))
