# cloud-metadata implementation plan

Status: draft. Source: `DESIGN.md` (section 13 gives the phase summary; this
file gives the commit-level breakdown). The project name stays
`cloud-metadata` (published on PyPI since 1.1.0).

Assumption: the git repository already exists and its first commit contains
`DESIGN.md` and `hackweek.md`.

## Source material

Detection code is ported from
[cloud-registration-engine](https://github.com/SUSE-Enceladus/cloud-registration-engine),
file `src/registration_engine/provider.py`, pinned at commit
`84815e24604012832bcafee155cc1a560ebf11e0`. The file is GPL-3.0-or-later.

| Original | Used in | How |
|---|---|---|
| `check_imds_endpoint` | step 9 | Model for the request wrapper (method, headers, timeout, status and body). Switched from `requests` to `urllib`. |
| `check_dmi_files` | step 16 | Near-verbatim. Generalised from hard-coded strings to each spec's `dmi_match`. |
| `check_dmidecode` | step 18 | Near-verbatim. Same fixed argument list and 5-second timeout. |
| `check_azure_imds`, `check_gcp_imds`, `check_aws_imds` | steps 12, 17, 20-22 | Replaced by the probe loop. Their URLs, headers and the AWS token flow become provider data. |
| `detect_cloud_provider` | step 18 | Reordered (DMI first) and raises `ProviderNotDetected` instead of returning `"unknown"`. |

Also check `tests/data/dmi/{aws,azure,gcp}` in that repository when writing
the DMI tests in step 16.

Rules for ported code:

- Keep the original copyright notice in each file that contains ported code,
  next to the SUSE header.
- Name the source function in the commit message, for example
  `Port DMI matching from registration-engine`.
- Port the behaviour first and refactor in a later commit only if the diff
  would otherwise be too large to review.

## How to use this plan

- One PR per phase. One commit per numbered step. Reviewers can go commit by
  commit.
- Tick the box in the commit that completes the step.
- If a step turns out to be too large, split it and renumber. Do not make the
  diff bigger.

## Rules for every commit

- `ruff check`, `ruff format --check` and `pytest` pass. From step 4 on,
  `make check` runs these gates and also runs in CI.
- The commit contains its own tests. A commit never leaves new code untested
  for a later commit to cover.
- Target size: about 200 changed lines or fewer, not counting fixtures and
  generated files.
- A commit depends only on earlier commits.
- No network access in tests (see `DESIGN.md` section 11).
- Every new source file starts with the SUSE copyright header and the
  GPL-3.0-or-later notice.
- Commit messages use the imperative mood and a short subject, for example
  `Add ProviderSpec dataclasses`.

## Overview

| PR | Phase | Steps | Result |
|---|---|---|---|
| 1 | Scaffold | 1-4 | Empty package builds, lint and CI are green |
| 2 | Foundations | 5-9 | Errors, `ProviderSpec` with validation, HTTP wrapper |
| 3 | Engine | 10-14 | Fetch, auth flow, cache, key resolution, helpers |
| 4 | Registry and detection | 15-18 | Detection works with fake specs |
| 5 | Providers | 19-25 | Five real providers with fixtures |
| 6 | API and CLI | 26-30 | `cm.get()` and `cloud-metadata` work end to end |
| 7 | Extensibility | 31 | Runtime `register()` proven by test |
| 8 | Quality | 32 | Coverage and Python version matrix |
| 9 | Docs and packaging | 33-35 | README, RPM spec, smoke test |
| 10 | IPv4 and IPv6 keys | 36-39 | Address family is part of the key name |
| 11 | Scope-less `ipv6` key | 40-43 | One IPv6 key that works on every cloud |

Phase 4 uses fake specs in its tests, so detection does not wait for the real
providers in phase 5.

---

## PR 1: Scaffold (design phase 1)

Done when: `poetry build` and `ruff check` pass, and CI is green.

- [x] **1. Repository hygiene.**
  Files: `.gitignore` (Python, Poetry, ruff and pytest caches, `dist/`),
  `LICENSE` (GPL-3.0-or-later).
  Tests: none (no code yet).
- [x] **2. Package metadata and empty package.**
  Files: `pyproject.toml` (`poetry-core>=1.8.1` backend, metadata in
  `[tool.poetry]` because SLE 15 SP7 has poetry-core 1.8.1 and no PEP 621
  support, `python = ">=3.11"`, `jmespath` dependency,
  `[tool.poetry.scripts] cloud-metadata = "cloud_metadata.cli:main"`),
  `src/cloud_metadata/__init__.py` (header and `__version__` only).
  Done when: `poetry build` produces an sdist and a wheel.
  Note: the script entry point refers to `cli.py`, which does not exist until
  step 27. Nothing runs it before then, but do not install and run the script
  in the meantime.
- [x] **3. Ruff and pytest configuration.**
  Files: ruff and pytest sections in `pyproject.toml`
  (`target-version = "py311"`, `line-length = 88`, rules `E F I UP B SIM D PL
  RUF S PT`; per-file ignores for `tests/`: `D`, `S101`, `PLR2004`),
  `tests/test_import.py` (imports the package, checks `__version__`).
  Tests: the smoke test.
- [x] **4. Makefile and CI.**
  Files: `Makefile` (`lint`, `fmt`, `test`, `build`, `check`),
  `.github/workflows/ci.yml` (Python 3.11, runs `make check`).
  Done when: `make check` passes locally and in CI.

## PR 2: Foundations (design phase 2)

Done when: tests cover URL building (IPv4, IPv6, DNS), scheme rejection and
every validation error.

- [x] **5. Exception hierarchy.**
  Files: `errors.py`, `tests/test_errors.py`.
  Scope: `CloudMetadataError` and the three subclasses from `DESIGN.md`
  section 9. Tests check the inheritance and that messages are kept.
- [x] **6. `ProviderSpec` dataclasses without validation.**
  Files: `providers/__init__.py` (empty for now), `providers/_spec.py`,
  `tests/test_spec.py`.
  Scope: `Probe`, `Auth`, `Document` and `ProviderSpec`, frozen, with the
  fields from `DESIGN.md` section 5. `Probe` holds a path relative to
  `base_urls`, not a full URL. Tests build the AWS example from the design as
  a smoke check.
- [x] **7. Validate `name` and `keys`.**
  Files: `providers/_spec.py`, `tests/test_spec.py`.
  Scope: `__post_init__` checks that `name` is non-empty and that every `keys`
  entry names a defined document. Errors name the offending field.
- [x] **8. Validate documents, URLs and `auth`.**
  Files: `providers/_spec.py`, `tests/test_spec.py`.
  Scope: document format is `json` or `text`. A `text` document with an
  expression is rejected. A `json` document without an expression is
  accepted. All `base_urls` use the `http` scheme. Probe and document paths
  start with `/`. `auth` has `method`, `path` and `apply_header`, and they
  are consistent. One test per error.
- [x] **9. HTTP wrapper.**
  Files: `_http.py`, `tests/test_http.py`.
  Scope: scheme check, URL joining for IPv4, IPv6 (`[fd00:ec2::254]`) and DNS
  base URLs, a `request(method, url, headers, timeout)` function around
  `urllib.request.urlopen`, and mapping of `URLError`, `HTTPError` and
  timeouts to `MetadataUnavailable`. The narrow `S310` ignore lives here.
  Ports the shape of `check_imds_endpoint` (see Source material). Tests mock
  `urlopen`.

## PR 3: Engine (design phase 3)

Done when: the AWS and Alibaba token flows pass with mocked opener.

- [x] **9b. Bypass proxies in the HTTP wrapper.**
  Files: `_http.py`, `tests/test_http.py`, `DESIGN.md` (section 11).
  Scope: use one opener with an empty `ProxyHandler`, so `http_proxy` and
  similar variables never capture link-local metadata requests. Tests now
  mock the opener instead of `urlopen`. Goes first because every engine test
  depends on how requests are mocked.
- [x] **10. Fetch one document.**
  Files: `engine.py`, `tests/test_engine.py`.
  Scope: send `request_headers`, return the parsed body for `json` and the
  stripped string for `text`.
- [x] **11. Try `base_urls` in order.**
  Files: `engine.py`, `tests/test_engine.py`.
  Scope: fall back to the next base URL when one is unreachable. If all fail,
  raise `MetadataUnavailable` with the last error.
- [x] **12. Token authentication flow.**
  Files: `engine.py`, `tests/conftest.py`, `tests/test_engine.py`.
  Scope: `engine.request(spec, path, method=..., timeout=...)` sends the token
  request from `auth`, applies the token header to later requests, replaces a
  token rejected with `401` once, and falls back to plain requests if the
  token request fails (AWS IMDSv1, Alibaba). The token, or its failure, is
  cached per provider until `clear_cache()`. The flow mirrors the
  token-then-query logic of `check_aws_imds`. Detection probes reuse
  `request()` in step 17.
- [x] **12b. Hop-limit message.**
  Files: `engine.py`, `tests/test_engine.py`.
  Scope: when the token request timed out and the plain request then fails
  with `401` or `403`, the error message names the AWS hop limit (typical in
  containers with `HttpPutResponseHopLimit` of 1). Other failures keep the
  generic message, and a timeout alone does not warn when the plain request
  works.
- [x] **13. Document cache and key resolution.**
  Files: `engine.py`, `tests/test_engine.py`.
  Scope: cache documents per provider for the process (`get_document`),
  `evaluate(spec, expression, document=None)` returning the raw value,
  `resolve(spec, key)` returning a string (other values as compact JSON),
  lazy `import jmespath`, `None` expression means whole body, unmapped key,
  empty value or HTTP 404 on the document raises `KeyNotAvailable` (AWS
  answers 404 for a missing `public-ipv4`). Invalid expressions raise
  `ValueError`. Tests check in a subprocess that importing `engine` does not
  load `jmespath`.
- [x] **14. Custom JMESPath functions.**
  Files: `functions.py`, `engine.py`, `tests/test_functions.py`.
  Scope: `basename` and `strip_zone_suffix` registered through
  `jmespath.Options(custom_functions=...)`, used by the engine for all
  expressions. Both accept
  `null` and return `null`, so a missing field becomes `KeyNotAvailable`
  instead of a type error. Options are built lazily by `get_options()`.

## PR 4: Registry and detection (design phase 4)

Done when: tests cover each cloud's DMI match, IMDS confirm and fallback,
`dmidecode`, unknown, and cache invalidation.

- [x] **15. Registry.**
  Files: `providers/__init__.py`, `tests/test_registry.py`.
  Scope: ordered registry, `register(spec, replace=False)`, `unregister`,
  `providers()`. Duplicates raise `ValueError` unless `replace=True`.
  `register` and `unregister` clear the detection and document caches
  through a small callback list, so `providers` does not import `engine` or
  `detect`.
- [x] **16. DMI reading and matching.**
  Files: `detect.py`, `tests/test_detect_dmi.py`.
  Scope: read `sys_vendor`, `product_name` and `chassis_asset_tag` from
  `DMI_DIR_PATH` (default `/sys/class/dmi/id`), compare lowercase with each
  spec's `dmi_match`. Return `str | None`. Ported from `check_dmi_files`:
  keep the copyright notice and skip unreadable files. Tests use `tmp_path`
  and fake specs.
- [x] **17. IMDS probe loop.**
  Files: `detect.py`, `tests/test_detect_imds.py`.
  Scope: one function that sends each of a spec's `probes` through the
  engine request path from step 12 (headers and token flow, over every base
  URL) and returns true if any returns `200`. It replaces the three
  `check_*_imds` functions in the old code. Tests include an IMDSv2-only fake
  that answers `401` to unauthenticated requests. Mocked `urlopen`.
- [x] **18. Detection orchestration.**
  Files: `detect.py`, `tests/test_detect.py`.
  Scope: the order in `DESIGN.md` section 8: `CLOUD_METADATA_PROVIDER`
  override (must be registered), DMI, IMDS confirm (warn and trust DMI when
  probes fail), probe all in registry order, `dmidecode -s
  system-manufacturer` through `subprocess` with a fixed argument list,
  `ProviderNotDetected`. The `dmidecode` part is ported from
  `check_dmidecode`, matching against `dmi_match`. Cache for the process,
  cleared by the registry callbacks. Tests use fake specs for every branch.

## PR 5: Providers (design phase 5)

Done when: every standard key resolves per fixture and missing-key cases are
asserted.

Each provider commit checks the mapping against the cloud's live
documentation, records fixtures, and removes the "unverified" wording for
that column in `DESIGN.md` section 6. Fixtures stay documentation-derived
until real captures are available (`DESIGN.md` section 14).

- [x] **19. Fixture layout and test helper.**
  Files: `tests/conftest.py`, `tests/fixtures/README.md`.
  Scope: a helper that serves files from `tests/fixtures/<provider>/` through
  a mocked opener, keyed by URL path. A self-test of the helper uses a
  throwaway fixture directory.
- [x] **20. `amazon`.**
  Files: `providers/amazon.py`, `tests/fixtures/amazon/*`,
  `tests/providers/test_amazon.py`.
  Scope: all eight keys, IMDSv2 token flow and IMDSv1 fallback. Base URLs
  `169.254.169.254` and `[fd00:ec2::254]`, probe path `/latest/meta-data/`
  (from `check_aws_imds`).
- [x] **21. `microsoft`.**
  Files: `providers/microsoft.py`, fixtures, test.
  Scope: `Metadata: true` header, `image-id` unavailable case. Base URLs
  `169.254.169.254` and `[::ffff:169.254.169.254]`, probe path
  `/metadata/instance?api-version=2021-02-01` (from `check_azure_imds`).
- [x] **22. `google`.**
  Files: `providers/google.py`, fixtures, test.
  Scope: `Metadata-Flavor: Google`, uses `basename` and `strip_zone_suffix`.
  Base URLs in order: `metadata.google.internal`, `169.254.169.254`,
  `[::ffff:169.254.169.254]`. Probe path `/computeMetadata/v1/` (from
  `check_gcp_imds`).
- [x] **23. `oracle`.**
  Files: `providers/oracle.py`, fixtures, test.
  Scope: `Authorization: Bearer Oracle`, `/opc/v2/` paths, separate VNIC
  document, `public-ipv4` and `public-ipv6` raise `KeyNotAvailable`
  (named `public-ip` before step 36). Verifies the endpoints
  (open item in `DESIGN.md` section 15).
- [x] **24. `alibaba`.**
  Files: `providers/alibaba.py`, fixtures, test.
  Scope: base address `100.100.100.200`, token flow with
  `X-aliyun-ecs-metadata-token`, plain fallback, text documents. Verifies the
  endpoints (open item in `DESIGN.md` section 15).
- [x] **25. Built-in registration and matrix test.**
  Files: `providers/__init__.py`, `tests/providers/test_matrix.py`.
  Scope: register the five providers at import time in the fixed order
  `amazon`, `microsoft`, `google`, `oracle`, `alibaba`. The matrix test
  checks that for every provider and every standard key the result is either
  a non-empty string or a `KeyNotAvailable` that the test lists explicitly.

## PR 6: Public API and CLI (design phase 6)

Done when: CLI tests check output and exit codes.

- [x] **25b. Move the registry to `registry.py`.**
  Files: `registry.py` (moved from `providers/__init__.py`), `engine.py`,
  `detect.py`, tests.
  Scope: the public API in step 26 defines a function `cloud_metadata.providers()`,
  which would hide the `cloud_metadata.providers` subpackage as an attribute
  and break `from cloud_metadata import providers`. The registry therefore
  moves to its own module, `providers()` becomes `registry.names()`, and
  `providers/` holds only data modules. No behaviour change.
- [x] **26. Public API.**
  Files: `__init__.py`, `tests/test_api.py`.
  Scope: `detect_provider`, `get`, `query`, `keys`, `providers`, `register`,
  `unregister`, with `__all__`. `get` and `query` accept keyword-only
  `provider=None` and `timeout=None` (see `DESIGN.md` section 9).
- [x] **27. CLI skeleton, `provider` and `keys`.**
  Files: `cli.py`, `tests/test_cli.py`.
  Scope: `main(argv=None) -> int`, argparse subcommands, stdout for values and
  stderr for messages, exit code mapping function. A test checks that
  running these two commands does not import `jmespath`.
- [x] **28. `get` command.**
  Files: `cli.py`, `tests/test_cli.py`.
  Scope: `get <key>`, bare value on stdout, exit codes 2, 3 and 4.
- [x] **29. `query` and `raw`.**
  Files: `cli.py`, `tests/test_cli.py`.
  Scope: `query '<jmespath>' [--document NAME]` and `raw [--document NAME]`.
  Non-string results print as JSON.
- [x] **30. `--provider`, `--timeout` and exit-code table.**
  Files: `cli.py`, `tests/test_cli.py`.
  Scope: options on the commands that need them, unknown provider name exits
  with 2, parametrised test over the exit-code table in `DESIGN.md`
  section 10.

## PR 7: Extensibility (design phase 7)

Done when: a fake provider is detected and queried with no engine change.

- [x] **31. Runtime registration test.**
  Files: `tests/test_extensibility.py`.
  Scope: `register()` a fake provider with a tmp DMI directory and mocked
  `urlopen`. It is detected and `get()` works. Also cover `replace=True`, the
  duplicate-name `ValueError`, `unregister`, and cache invalidation. Fix any
  engine or registry bug the test finds, in the same PR as a separate commit.
  The test found no bugs, so the PR has no fix commit.

## PR 8: Quality (design phase 8)

Done when: all gates are green.

- [x] **32. Coverage and Python matrix.**
  Files: `pyproject.toml`, `Makefile`, `.github/workflows/ci.yml`.
  Scope: `pytest-cov` with a coverage report (no threshold yet), CI matrix for
  Python 3.11, 3.12 and 3.13, and any remaining ruff findings. The gates have
  run since PR 1, so this PR should be small.
  Coverage is 100% (line and branch) after this step, so the PR also adds the
  two missing tests and narrows `_fetch_token` to take the `Auth`. No
  threshold is enforced.

## PR 9: Docs and packaging (design phase 9)

Done when: `rpmlint` is clean and a clean-venv install passes the smoke test.

- [x] **33. README.**
  Files: `README.md`.
  Scope: install, CLI and API usage, provider and key table, known gaps (OCI
  public IP, Azure image ID), Python interpreter size note, exit codes.
  Also add `readme = "README.md"` to `pyproject.toml` (left out in step 2
  because `poetry build` fails while the file is missing).
- [x] **34. RPM spec.**
  Files: `python-cloud-metadata.spec`.
  Scope: as in `DESIGN.md` section 12. Resolves the Python 3.11 flavour
  macro (open item).
  The spec skips Python flavours older than 3.11 with `%sle15_python_module_pythons`
  and per-package `skip_python*` macros. The sdist now includes `tests/`, so
  `%check` can run the suite (`include` in `[tool.poetry]`).
- [x] **35. Packaging verification and open items.**
  Files: `DESIGN.md` (sections 12 and 15), `README.md`,
  `python-cloud-metadata.changes`.
  Scope: install the wheel into a clean venv and run `cloud-metadata keys`,
  `cloud-metadata --help` and `python -c "import cloud_metadata"` (done), add
  the `.changes` file, and update `DESIGN.md` section 15. `rpmlint`,
  `rpmbuild` and `rpmspec` are not available on the development machine, so
  the spec is documented as unbuilt and unlinted in the README and `DESIGN.md`,
  and the open items now say to run `osc build` and `rpmlint`.
## PR 10: IPv4 and IPv6 keys (after design phase 9)

Done when: every provider reports the IPv4 and IPv6 address keys separately,
and the gaps are documented.

- [x] **36. Replace `private-ip` and `public-ip` with IPv4 and IPv6 keys.**
  Files: `providers/_spec.py`, the five provider modules, fixtures, tests.
  Scope: `STANDARD_KEYS` becomes `private-ipv4`, `private-ipv6`, `public-ipv4`
  and `public-ipv6`. AWS `private-ipv4` moves to `local-ipv4`, and
  `public-ipv6` maps to `ipv6`. Azure maps both IPv6 keys. Oracle maps
  `private-ipv6` to the VNIC `ipv6Addresses`. Alibaba IPv6 stays unmapped, and
  Google IPv6 is mapped in step 39 (see `DESIGN.md` section 6).
- [x] **37. Oracle IPv6-only endpoint.**
  Files: `providers/oracle.py`, `tests/providers/test_oracle.py`.
  Scope: add `[fd00:c1::a9fe:a9fe]` as a base URL for IPv6-only VNICs.
- [x] **38. Document the IPv4 and IPv6 keys.**
  Files: `DESIGN.md`, `README.md`, `PLAN.md`.
- [x] **39. Map Google IPv6 by address range.**
  Files: `functions.py`, `providers/google.py`, fixtures, tests, docs.
  Scope: `ipv6_private` and `ipv6_public` JMESPath helpers pick the first
  unique local (`fc00::/7`) or global unicast (`2000::/3`) address from
  `networkInterfaces[0].ipv6s`. The JSON shape is unconfirmed, so the helpers
  accept a string or a list, with or without a prefix length.

## PR 11: scope-less `ipv6` key (after PR 10)

Done when: every provider returns an IPv6 address through one `ipv6` key,
including Alibaba, whose metadata cannot tell public from private IPv6.

- [x] **40. Dependent document paths.**
  Files: `providers/_spec.py`, `engine.py`, tests.
  Scope: `Document(path, format, params)`. A path placeholder such as `{mac}`
  is filled from a `text` document named in `params`. Validation rejects
  mismatched placeholders, unknown or non-text documents and cycles. The
  engine fetches the dependency first, caches it, and URL-quotes the value so
  it cannot change the path.
- [x] **41. Text expressions and `first_ipv6`.**
  Files: `providers/_spec.py`, `functions.py`, tests.
  Scope: a key may have an expression on a `text` document (`@` is the
  string). `first_ipv6` accepts a string or list and strips brackets, quotes
  and a prefix length.
- [x] **42. `ipv6` key on all providers.**
  Files: `providers/*.py`, fixtures, tests.
  Scope: `ipv6` is the first IPv6 address of the primary interface, scope not
  specified. Alibaba maps it through the `mac` document.
- [x] **43. Document the `ipv6` key.**
  Files: `DESIGN.md`, `README.md`, `PLAN.md`.

---

## Cross-cutting decisions

- Name: `cloud-metadata` (CLI), `cloud_metadata` (import), no rename.
- `get(key, *, provider=None, timeout=None)` and `query(...)` take the same
  options as the CLI, so the CLI does not need globals.
- A `json` document with no expression means the whole parsed body. `raw`
  relies on this.
- Test-only ruff ignores: `D`, `S101`, `PLR2004`.
- A `Probe` is a path resolved against `base_urls` and sent through the
  normal auth flow. It is not a full URL. This keeps detection working on
  IMDSv2-only AWS instances.
- Detection is ported from cloud-registration-engine (see Source material),
  with DMI checked before IMDS.

## Risks to the plan

| Risk | Handling |
|---|---|
| Cloud docs differ from the mapping table | Each provider commit adjusts the table and fixtures. Fixtures are replaced by real captures later. |
| A provider commit needs an engine change | Make the engine change a separate commit before it, in the same PR. |
| Step 12 grows too large | Split the hop-limit message into its own commit. |
| No SUSE build host for step 35 | Lint only and document the spec as unbuilt. |
