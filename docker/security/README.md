# Verified Expat backport

The upstream CVE-2026-137992 fix was merged on 30 November 2026, before a packaged release was available. The build uses official Expat 2.11.0 plus exactly that merged patch. It does not rename an unpatched package or pretend an unreleased 2.12 version exists.

| Input | SHA-256 |
|---|---|
| Expat 2.11.0 source `.tar.xz` | `61e7614b602201c28a189dafee78f5bceaee192bbde46a930752ff09cf5542fa` |
| Merged patch `accaab524822d6191bc2ddbeeb7f01e0a56c37fc` | `55350bc82eeb09b0626bda68f590ebdeafc271b064b947e7cbd40e4924df2351` |
| Official CPython 3.12.16 source `.tar.xz` | `b5796915dc45ff745cfb4e990a7e7c93d6f546328a102ce31448d69ebc37575c` |

`fetch.py` rejects checksum mismatches. `build-expat.sh` applies the patch with zero fuzz, runs the native Expat suite, produces a transparently versioned `libexpat1 2.11.0-0kls1` Debian package, and rebuilds CPython's matching `pyexpat` extension against that shared library. This second step is necessary because the official Python base embeds old Expat statically.

The build runs all 70 CPython `test_pyexpat` tests and a bounded 100,000-declaration compatibility check. Runtime verification checks both native/Python version linkage. The separate `scripts/probe-expat-regression.py` uses both 100,000 duplicate declarations and 100,000 repeated elements to exercise the actual quadratic `storeAtts` path; before/after evidence is recorded separately. Build tools and source trees stay in the build stage; the final base retains the real package database, copyright, patch and test evidence under `/usr/local/share/kls-security`.

Run `scripts/build-secure-base.ps1` before a direct backend Docker build. The local and cloud build wrappers do this automatically. Backend images deliberately reuse the verified local base without `--pull`; only its official upstream inputs and frontend bases use `--pull`. Final application images contain all inherited layers and do not need the local base tag in EKS.

Scanner reports must be retained. A vendor database can still flag an unreleased project backport; resolve that exact image/component with recorded patch and runtime evidence, never with a blanket severity suppression. See the final security assessment/VEX and release image digests. No risk acceptance of unpatched code is implied.

Sources: [merged upstream fix](https://github.com/libexpat/libexpat/pull/1537), [Expat releases](https://github.com/libexpat/libexpat/releases), [CPython source checksums](https://www.python.org/downloads/release/python-31216/).
