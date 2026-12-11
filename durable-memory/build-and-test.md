# awssim build and test

- Requirements: Python 3.12+, Maven 3.9+, GraalVM JDK 25 with `native-image`, a C toolchain.
- Build: `python3 scripts/build.py --native` (see README.md for the output path and run options).
- Tests: run the `scripts/test-*.py` scripts relevant to your change; the exact list and order that CI uses is in `.github/workflows/ci.yml`.
- Some tests fetch a checksum-pinned client first (`scripts/fetch-*`/`download-*`).
