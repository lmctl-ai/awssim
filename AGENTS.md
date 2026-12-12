# awssim agent guide

awssim is a local AWS emulator shipped as one native executable. It is an overlay on the pinned upstream Floci 2.3.0 (see `upstream.lock.json`); it is not a GitHub fork.

Start at `durable-memory/index.md` for design notes, status and next steps.

## Relationships

```repo-map
repo: lmctl-ai/awssim
tests: lmctl-ai/lmaws   # CI runs the pinned lmaws client against it
dependents: lmctlhq/cloudop
```

## Rules for agents

- Do not edit pinned upstream code in place. Changes live in the overlay under `src/` and are tracked by `overlay.lock.json`; keep the `*.lock.json` files consistent with what you change.
- `VERSION` is derived by CI (`scripts/derive-release-version.sh`); do not hand-bump it.
- Never commit secrets or credentials. Emulator credentials are dummy values.
- Do not touch `.github/workflows/` unless the task is about CI. A push to main triggers CI and a release, so keep docs-only changes docs-only.

## Build and test

See `README.md` and `durable-memory/build-and-test.md`. Test scripts are `scripts/test-*.py` / `scripts/test-*.sh`; the native build needs GraalVM 25, Maven and Python 3.12+.
