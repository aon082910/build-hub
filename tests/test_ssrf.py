"""SSRF guard on image-URL search, admin gate on the AI draft route, BOM input caps."""

from __future__ import annotations

import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

_TMP = Path(tempfile.mkdtemp(prefix="buildhub_ssrf_"))
os.environ.setdefault("BUILDHUB_DB_URL", f"sqlite:///{(_TMP / 't.db').as_posix()}")
os.environ.setdefault("BUILDHUB_MEDIA_DIR", str(_TMP / "media"))
os.environ.pop("BUILDHUB_ADMIN_TOKEN", None)

from fastapi.testclient import TestClient  # noqa: E402

from buildhub.api.main import app  # noqa: E402
from buildhub.util.ssrf import UnsafeURL, check_public_url  # noqa: E402
from signin_helpers import signed_in  # noqa: E402

# S-TOK-2: the old BUILDHUB_ADMIN_TOKEN works only before its cut-off date. Pin the clock to a day before it, so
# these checks do not start to fail on that date (tests/test_api_tokens.py tests the cut-off itself).
import datetime as _dt  # noqa: E402
from buildhub import tokens as _tokens  # noqa: E402

_tokens.now = lambda: _dt.datetime(2026, 12, 21, tzinfo=_dt.timezone.utc)

FAILS: list[str] = []


def check(label, got, want):
    ok = got == want
    print(f"  {'ok  ' if ok else 'FAIL'}  {label}" + ("" if ok else f"  (got {got!r}, want {want!r})"))
    if not ok:
        FAILS.append(label)


def refused(url):
    try:
        check_public_url(url)
        return False
    except UnsafeURL:
        return True


def run() -> int:
    print("\nURL guard")
    for u in ["http://169.254.169.254/latest/meta-data/", "http://127.0.0.1:8000/admin", "http://localhost/x",
              "http://10.0.0.5/a.png", "http://192.168.1.144/a.png", "http://[::1]/a.png", "file:///etc/passwd",
              "ftp://example.com/a.png", "gopher://x/", "http:///nohost", "http://0.0.0.0/"]:
        check(f"refuses {u}", refused(u), True)

    print("\nroutes")
    with signed_in(app, raise_server_exceptions=False) as c:
        r = c.post("/api/search/image", data={"image_url": "http://169.254.169.254/latest/meta-data/"})
        check("API route refuses metadata URL with 400", r.status_code, 400)
        r = c.post("/search/image", data={"image_url": "http://127.0.0.1:1/x"})
        check("HTML route shows a plain error, not a 500", r.status_code, 200)
        check("and leaks no exception text", "Errno" in r.text or "Traceback" in r.text, False)
        r = c.post("/api/bom", json={"items": [["x", "abc"]]})
        check("bad quantity is 400, not 500", r.status_code, 400)
        r = c.post("/api/bom", json={"items": [["x", 1]] * 501})
        check("too many lines is 413", r.status_code, 413)
        r = c.post("/api/bom", json={"items": 5})
        check("non-list items is 400", r.status_code, 400)

        print("\nAI route needs a signed-in admin or the admin token")
        with TestClient(app, raise_server_exceptions=False, client=("203.0.113.9", 51000)) as remote:
            r = remote.post("/bom/generate", data={"description": "a 3d printer"})
            check("remote caller not signed in refused (401)", r.status_code, 401)
        with TestClient(app, raise_server_exceptions=False, client=("127.0.0.1", 51001)) as loop:
            r = loop.post("/bom/generate", data={"description": "a 3d printer"})
            check("localhost alone is not enough any more (401)", r.status_code, 401)
        r = c.post("/bom/generate", data={"description": "x" * 2001})
        check("signed-in admin: over-long description refused or AI disabled (never 500)",
              r.status_code in (200, 413), True)
        os.environ["BUILDHUB_ADMIN_TOKEN"] = "s3cret"
        with TestClient(app, raise_server_exceptions=False, client=("203.0.113.9", 51000)) as remote:
            r = remote.post("/bom/generate", data={"description": "a 3d printer"})
            check("with token set but none supplied: 401", r.status_code, 401)
        with TestClient(app, raise_server_exceptions=False, client=("203.0.113.9", 51000)) as remote:
            r = remote.post("/bom/generate", data={"description": "x" * 2001},
                            headers={"Authorization": "Bearer s3cret"})
            check("script with the token: refused or AI disabled (never 500)", r.status_code in (200, 413), True)
        os.environ.pop("BUILDHUB_ADMIN_TOKEN", None)

    print("\n" + "=" * 62)
    if FAILS:
        print(f"{len(FAILS)} FAILURES")
        return 1
    print("ssrf and AI gate OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(run())
