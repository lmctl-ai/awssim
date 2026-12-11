# awssim overview

awssim is a local AWS emulator packaged as one native executable. It is built from pinned upstream Floci 2.3.0 (`upstream.lock.json`) plus an overlay in `src/main/`.

- `scripts/build.py` fetches/verifies the pinned upstream and builds the executable.
- `scripts/test-*` hold the test suites; `examples/` has sample configs and clients.
- `*.lock.json` pin upstream, overlay, and test-client checksums.
- Default bind is loopback only; storage is in memory unless `--data-dir` is given.
- Releases are published by CI from main (`scripts/publish-release.sh`).
