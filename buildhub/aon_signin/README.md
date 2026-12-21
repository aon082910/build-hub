# aon_signin (vendored)

Python reference module for the AoN Sign-In Spec.

- Source: private repo `aon082910/aon-signin`, tag `v2.1.0` (merge commit `b038548`), folder `python/aon_signin/`.
- `testdata/cases.json` is `conformance/cases.json` from the same tag. Keep the module and the cases together: update both from one tag, never one alone.
- The `.py` files are byte-identical to the tag. Do not edit them here. Fix bugs upstream, tag a new version, then copy the folder again.
- Runtime dependencies: `argon2-cffi` and `bcrypt` (both in `requirements.txt`). The optional parts `one_account.py`, `seal.py` and `sso.py` (not imported by the package; the app imports them by name) also need `cryptography` and, for the QR code, `segno` (both in `requirements.txt`).
- Tests: `tests/test_signin_conformance.py` runs this folder's own pytest tests (`test_conformance*.py`, `test_unit.py`, `test_seal.py`, `test_one_account.py`) against `testdata/cases.json`. It fails, never skips, when pytest or the cases are missing.

To update:

```
cd "D:\AI Projects\AoN-Unraid-Apps\Shared Sign-In"
git archive <tag> python/aon_signin conformance/cases.json | tar -x -C <scratch dir>
```

Then copy `python/aon_signin/*.py` here and `conformance/cases.json` to `testdata/`, and change the tag above.
