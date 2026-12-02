# awssim

Documentation: [Quick reference](https://www.lmctl.com/tools/awssim/) · [LLM skill](https://www.lmctl.com/tools/awssim/skill.html) · [Guide](https://www.lmctl.com/tools/awssim/guide.html) · [Reference](https://www.lmctl.com/tools/awssim/reference.html)

Local AWS emulator on `127.0.0.1:4566`, built on [Floci](https://github.com/floci-io/floci).
One native executable. S3, DynamoDB and SQS need neither Java nor Docker at runtime.

```sh
awssim --version
awssim serve
# In another terminal (AWS CLI installed):
export AWS_ACCESS_KEY_ID=test AWS_SECRET_ACCESS_KEY=test AWS_DEFAULT_REGION=us-east-1
aws --endpoint-url http://127.0.0.1:4566 s3 mb s3://hello-awssim
aws --endpoint-url http://127.0.0.1:4566 s3 ls
```

`start` is an alias for foreground `serve`; stop with Ctrl-C. Use `--port 4567`
for another port, or `--data-dir ./state` to persist state across restarts.
Without `--data-dir`, storage is in memory. Health is `GET /_floci/health`.
The HTTP listener is loopback-only. EC2 is disabled by default because upstream
starts an additional wildcard-bound IMDS listener on port 9169. Set
`FLOCI_SERVICES_EC2_ENABLED=true` to opt into that container-oriented behavior. Upstream Docker-backed services such as Lambda
and RDS retain their Docker requirements and are outside the initial acceptance suite.
Docker resources default to the `awssim` namespace so startup reconciliation cannot
adopt a stock Floci deployment's containers on the same port. Advanced users can
set `FLOCI_DOCKER_RESOURCE_NAMESPACE` explicitly. An unreachable TCP Docker endpoint
inherits upstream's retry delays. Missing local sockets fail fast on POSIX;
Windows can take about a minute to start without Docker because of upstream retries.
Windows named-pipe Docker transport is deferred: the pinned upstream native image
lacks required JNA symbols. The standard no-Docker configuration uses an absent
Unix socket and the core AWS services remain available.

## Optional authentication and permissions

Open mode is the default. To enforce configured dummy credentials and policies:

```sh
awssim serve --auth enforce --auth-config examples/auth.json
# Equivalent: SIM_AUTH=enforce SIM_AUTH_CONFIG=examples/auth.json awssim serve
```

The example accepts `test/test`, allows the three supported services, and denies
Delete actions on resources whose ARN contains `protected`. Use dummy secrets only.
CLI options override environment. The config is loaded once at startup; restart to
rotate it. Invalid/missing config exits 2 without printing its contents.

Each `credentials` entry has `accessKeyId`, `secretAccessKey`, and an optional IAM
`policy`. Omit policy for authentication only. A present policy defaults to deny;
an empty `Statement` denies everything. Statements accept `Effect`, `Action`,
`Resource`, and optional `Sid`; Action/Resource accept strings or arrays with `*`
and `?` wildcards. Explicit Deny wins. Unknown policy/config fields fail startup.
Policies are attached to each configured key, including `test`; there is no admin
bypass. This reuses Floci's IAM evaluator and service action/resource mappings.

Enforced mode supports header SigV4 for path-style S3 and DynamoDB/SQS JSON APIs,
including SDK v2 signed S3 chunks/trailers. Supported operations are listed below. It checks timestamps within 15 minutes,
payload hashes when signed, and the chunk signature chain. S3 unsigned-payload
modes retain AWS's unsigned-body semantics. Bodies are capped at 16 MiB encoded.
The account is fixed to `000000000000`. Requests receive HTTP 403 with S3 XML or
AWS JSON errors. Only `GET /_floci/health` is anonymous; unsupported routes fail closed.

| Service | Enforced operations |
| --- | --- |
| S3 | Create/Delete bucket, List buckets/objects, Head bucket/object, Get/Put/Delete object, Get bucket location, bucket tags |
| DynamoDB | Create/Describe/Delete/List table, Put/Get/Delete/Update item, Query/Scan, resource tags |
| SQS | Create/Delete/Get/List queue, Get/Set attributes, Send/Receive/Delete message, Change message visibility, Purge queue, queue tags |

The SDK-added `x-id` and `fetch-owner` S3 query parameters are accepted (and covered by the signature); they never change the authorized action.

S3 copy, POST/batch/multipart operations, versioned requests, encoded slashes and
empty/dot path segments are rejected in enforced mode. This avoids claiming checks
for secondary resources that this subset does not authorize.

Presigned URLs, session tokens, SQS Query protocol, other services, and advanced IAM
conditions/principals/resource policies are deferred. This is a local test subset,
not a production IAM implementation. Evaluation covers the mapped operation and
resources; AWS dependent-action requirements for advanced request options are not
modeled. See [auth lessons](durable-memory/auth-2026-10-30.md).

```sh
# Existing open-mode suite, then the same operations with enforcement:
python3 scripts/test-integration.py dist/awssim
AWSSIM_TEST_AUTH=1 python3 scripts/test-integration.py dist/awssim
python3 scripts/test-auth.py dist/awssim
```

CI pins and checksum-verifies lmaws v0.1.27 on Linux and macOS. That release
still lacks the current lmcode schema flag and invocation manifest, so its SDK
integration is explicitly skipped while the simulator's AWS CLI and signed-HTTP
checks continue. Windows uses AWS CLI and signed HTTP because that client
release has no Windows asset. No client or compiler is needed at runtime.

## Build and test

Requires Python 3.12+, Maven 3.9+, and GraalVM 25 (`JAVA_HOME` and `PATH`).
Native compilation defaults to a 7 GiB heap; allow at least 10 GiB free RAM.
Set `NATIVE_XMX` to change the build heap budget. On memory-constrained macOS ARM64
runners, CI uses `NATIVE_XMX=5g NATIVE_USE_G1=1 NATIVE_DETACHED=1`: Maven
first prepares Quarkus native sources and exits, then `native-image` runs with
the generated arguments. This avoids keeping Maven resident during compilation.

```sh
python3 scripts/build.py
python3 scripts/test-cli.py dist/awssim
python3 scripts/test-integration.py dist/awssim
```

For JVM development use `python3 scripts/build.py --jvm`, then
`java -jar build/upstream-jvm/target/quarkus-app/quarkus-run.jar serve`.
Builds fetch source once; cached source is checksum-verified on every build.
With Maven dependencies cached, `python3 scripts/build.py --offline` and tests run without internet access.
Tests require AWS CLI (`aws`) and use explicit loopback endpoints and dummy credentials.
They force a nonexistent Docker socket and verify S3 bytes, DynamoDB items, SQS messages, occupied-port errors, graceful
shutdown, persistence across restart, and deletion of test resources.

`examples/templates-client.lms` is checked, compiled, and executed through
`run_lmcode` against the real lmaws SDK host in every Linux/macOS CI job. Schema
discovery, compilation and execution failures fail the job. Test tool versions
and native client SHA-256 checksums live in `test-tools.lock.json`; the fetcher
verifies the client asset and CI installs that exact compiler in a private prefix.

## Design

`upstream.lock.json` pins Floci 2.3.0, its Git commit, and source archive SHA-256.
The release had no attached native assets when this project was created. We compile
that source plus one small CLI overlay into a native image, retaining upstream's
native metadata and service implementation. We do not fork-mirror Floci or download
an emulator at runtime. `scripts/build.py` stages source under ignored `build/`.

Exit codes: 0 for success, 2 for invalid arguments, 3 for server startup failure.
CLI errors use `{"ok":false,"error":{"kind":"usage","message":"..."}}`.
Version/help are plain text; startup emits an `ok:true` endpoint envelope and server diagnostics go to stderr. AWS responses keep
upstream's AWS wire formats. CLI port/storage settings take precedence over environment;
other Floci environment configuration remains available. S3 SDK clients should use
path-style addressing.

Compatibility follows the pinned upstream; passing three service lifecycles does not
imply full AWS parity. Native builds and release publishing are owned by this repository.
MIT; upstream attribution is retained in `FLOCI-LICENSE`.

## CI and releases

Main pushes build and test Linux x64/arm64, macOS x64/arm64 and Windows x64.
Tags matching `v*` publish binaries and SHA256SUMS after all platform jobs pass.
macOS Intel uses GraalVM 25.0.1; other platforms use 25.0.2. Linux CI builds on
Ubuntu 22.04 and requires glibc 2.35+ and libz; Windows needs the Visual C++ runtime. All five platforms have passed native CLI and AWS service acceptance tests.

### Template-driven LMScript integration

Requires lmscript >= 0.2.501 (or lmscript-mono >= 2026-12-01).
Engines <= 0.2.444 are not supported for these examples. The verified CI pin is
stored only in `test-tools.lock.json`.

`examples/templates.lms` authors request bodies and the enforce-mode credential
policy with `_json_` blocks. It preserves numeric/list types and safely inserts
quotes, Unicode, backslashes and literal `${opaque}` text. `expand()` constructs
only non-JSON queue URLs and policy ARNs. With the pinned lmaws host,
`examples/templates-client.lms` passes the generated values to its schema to
create an owned S3 bucket, write an object, inspect its content digest, and clean up.

Run the complete isolated open/enforce example against a built simulator:

```sh
LMAWS_BINARY="$(python3 scripts/fetch-test-client.py)"
npm install --prefix .cache/lmctl --no-save --package-lock=false "@lmctl-ai/lmctl@$(python3 -c 'import json; print(json.load(open("test-tools.lock.json"))["lmscript"])')"
LMSCRIPT_BIN="$PWD/.cache/lmctl/node_modules/.bin/lmscript" \
LMAWS_BINARY="$LMAWS_BINARY" \
python3 scripts/test-templates.py "$PWD/dist/awssim"
```

Install the existing test dependency `awscli==1.44.0` in the Python environment
first; the wire checks use its Apache-2.0 botocore signer. For source-build checks,
set `LMSCRIPT_BIN` to a compiler built from an owned current mono worktree. These
commands use a private npm prefix and do not change the global compiler.

The runner creates temporary state and dummy `test/test` credentials and starts
its own loopback server. In each auth mode it checks SQS create/send/receive/delete,
S3 put/get byte equality, and DynamoDB create/put/get/delete with complete item
and UTF-8 byte equality. Quotes, backslashes, Unicode and a literal `${opaque}`
marker survive all three services. Current `_json_` blocks return `Data`; the
example explicitly calls `.value()` before writing or inspecting the JSON.

A recursive check rejects unresolved `${` placeholders in every generated
payload and policy. The only exceptions are exact hostile fixture values at
three named body fields and the SQS attribute field; arbitrary `${opaque}` text
elsewhere is rejected. This reconciles placeholder checking with intentional
opaque text instead of deleting or expanding the fixture.

Negative checks flip one bit of a valid SigV4 signature and assert the vendor
`SignatureDoesNotMatch` JSON 403 (open mode remains permissive). A second
`_json_` policy rewrites the same auth-config file. The same CreateQueue request
remains allowed before restart, then flips to `AccessDeniedException` after
restart in enforce mode. Open mode is the control and remains allowed. S3 policy
denials assert the XML code and message independently of SDK availability.

The lmaws SDK program runs in both auth modes, checks the S3 object key and
single-part content digest, and verifies cleanup. All 16 template check groups
are required; missing or incompatible schema discovery is an error, not a skip.
CI retains its compiler installation in a private prefix, with its version pinned
in the tool lock. Locally, run once with
`LMSCRIPT_BIN=/home/ubuntu/lmctl-mono/bin/lmscript` and once with
`LMSCRIPT_BIN="$(command -v lmscript)"`; neither changes the global installation.

All state disappears with the isolated server. Linux/macOS CI runs this suite;
Windows retains its existing wire/auth regression suite. Our Java auth error
responses use text blocks with per-value JSON/XML escaping, tested on all five
platforms.

`--auth-config FILE` (including `SIM_AUTH_CONFIG`) requires enforce mode.
Combining it with explicit or default open mode exits 2 with the JSON usage
message `auth config requires --auth enforce`; the file is never read in open
mode. The template harness supplies the file only when running enforce mode.
