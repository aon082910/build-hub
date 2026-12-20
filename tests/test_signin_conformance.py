"""AoN Sign-In Spec conformance for the vendored module (buildhub/aon_signin).

Runs the module's own tests (test_conformance.py, test_unit.py) against the shared
cases in buildhub/aon_signin/testdata/cases.json. Those tests use pytest, so this
plain script, which the CI loop runs like every other test, hands them to
pytest.main. It fails, never skips, when pytest or cases.json is missing: a
vendored copy without its cases must not pass quietly.
"""

from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

MODULE = ROOT / "buildhub" / "aon_signin"
CASES = MODULE / "testdata" / "cases.json"


def run() -> int:
    if not CASES.is_file():
        print(f"FAIL  {CASES} is missing: vendor the module and its cases together")
        return 1
    try:
        import pytest
    except ImportError:
        print("FAIL  pytest is not installed (pip install pytest); the module tests need it")
        return 1

    import buildhub.aon_signin as mod

    print(f"aon_signin spec {mod.SPEC_VERSION}, cases {CASES.relative_to(ROOT)}")
    # -p no:cacheprovider: write nothing into the source tree.
    code = pytest.main(["-q", "-p", "no:cacheprovider", "--rootdir", str(ROOT), str(MODULE)])
    if code != 0:
        print(f"FAIL  module tests exited with {int(code)}")
        return 1
    print("sign-in conformance OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(run())
