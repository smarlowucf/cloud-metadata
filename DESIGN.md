# cloud-metadata design

Status: draft. Origin: Hackweek project "Multi-cloud lightweight metadata CLI".

## 1. Purpose

Provide one command and one Python API that return the same standard
metadata values (instance ID, region, IP address, and so on) on every
supported public cloud. The cloud is detected automatically.

Existing cloud-specific tools each have a different interface. This package
hides those differences behind a table that maps standard keys to
per-cloud JMESPath expressions.

### Deviation from the Hackweek description

The Hackweek text asks for Go and Plugin Oriented Programming (POP). This
implementation uses Python and does not use POP, because the existing Python
packages that will consume the API can import it directly.

To keep the footprint small:

- `jmespath` is the only runtime dependency.
- HTTP uses `urllib` from the standard library.
- `jmespath` is imported lazily, so commands that do not evaluate
  expressions (`provider`, `keys`) do not load it.

The package still needs a Python interpreter. For minimal or container
images this is a real cost. A Go implementation remains a possible follow-up.

## 2. Goals and non-goals

### Goals

- Identical CLI and API for standard keys on every cloud.
- Automatic cloud detection.
- A simple per-cloud JMESPath-style mapping table.
- Python 3.11 or later, ruff-clean, built with `poetry-core` from `pyproject.toml`.
- Adding a cloud means adding one JSON data file and one line in
  `providers/data/index.json`.
- Plugging a provider in at runtime with `register()`.

### Non-goals (v1)

- POP or any plugin framework.
- Entry-point based discovery of third-party providers. The group name is
  not reserved either.
- Loading providers from config files (TOML or JSON).
- Writing metadata, or any call to an external service.
- Registering providers from the CLI. `register()` is Python-only.

## 3. Supported clouds

| Provider name | Cloud |
|---|---|
| `amazon` | AWS EC2 |
| `microsoft` | Azure |
| `google` | Google Compute Engine |
| `oracle` | Oracle Cloud Infrastructure |
| `alibaba` | Alibaba Cloud ECS |

The first three names match the constants in the existing
`src/registration_engine/provider.py` of
[cloud-registration-engine](https://github.com/SUSE-Enceladus/cloud-registration-engine),
which is the source of the detection logic (see section 8).

## 4. Architecture

```
pyproject.toml
python-cloud-metadata.spec
src/cloud_metadata/
  __init__.py     # get, detect_provider, query, keys, register, unregister, providers,
                  # clear_cache
  _http.py        # urllib wrapper, http-only scheme check
  errors.py       # exception hierarchy
  engine.py       # auth flow, document fetch and cache, key resolution
  detect.py       # DMI first, then IMDS probes, then dmidecode
  functions.py    # custom JMESPath helpers
  registry.py     # ordered registry, register/unregister
  providers/
    __init__.py   # empty package
    _spec.py      # ProviderSpec, Probe, Auth, Document, validation
    _loader.py    # reads the JSON data files into ProviderSpec objects
    data/
      index.json  # provider names in registry (and detection) order
      amazon.json microsoft.json google.json oracle.json alibaba.json
  cli.py
tests/
  fixtures/<provider>/...
```

Rules:

- Provider definitions are data only (JSON files). No engine or detection code
  is provider-specific.
- `engine.py` and `detect.py` work from `ProviderSpec` objects only.
- `functions.py` is the only non-data extension point for expressions.

## 5. Provider specification

Each provider is a `ProviderSpec` dataclass.

| Field | Meaning |
|---|---|
| `name` | Unique provider name. Non-empty. |
| `dmi_match` | Lowercase substrings matched against DMI values. |
| `probes` | Paths used to confirm the provider during detection. Each path is resolved against `base_urls` and sent with the same headers and `auth` flow as a normal request. A `200` response counts as a match. |
| `base_urls` | IMDS base URLs tried in order (IPv4, IPv6, DNS). |
| `request_headers` | Static headers sent on every request. |
| `auth` | Optional token flow (method, path, request headers, header to apply). |
| `documents` | Named documents: path and format (`json` or `text`). |
| `keys` | Standard key to `(document, expression)`. |
| `identities` | Named requests for a signed proof of identity (see below). |
| `api_version` | Optional: the default API version and where the service lists its versions (see below). |

Example (the real definition is `providers/data/amazon.json`; it adds a
`hostname` document and more keys), shown here as the equivalent Python:

```python
ProviderSpec(
    name="amazon",
    dmi_match=("amazon", "ec2"),
    probes=(Probe("/latest/meta-data/"),),
    base_urls=("http://169.254.169.254", "http://[fd00:ec2::254]"),
    auth=Auth(
        method="PUT",
        path="/latest/api/token",
        request_headers={"X-aws-ec2-metadata-token-ttl-seconds": "60"},
        apply_header="X-aws-ec2-metadata-token",
    ),
    documents={
        "identity": Document("/latest/dynamic/instance-identity/document", "json"),
        "public-ipv4": Document("/latest/meta-data/public-ipv4", "text"),
    },
    keys={
        "instance-id": ("identity", "instanceId"),
        "public-ipv4": ("public-ipv4", None),
    },
)
```

### Provider data files

The built-in providers are JSON files in `src/cloud_metadata/providers/data/`,
so that other implementations of the tool can read the same tables.
`providers/_loader.py` turns each file into a `ProviderSpec`, which then runs
its normal validation. The file layout is documented in the `_loader.py`
module docstring.

- Field names match the `ProviderSpec` fields. `documents` is a list of
  objects with a `name` field, and each key is an object with `document` and
  an optional `expression`.
- Order lives in the data and does not depend on the order of JSON object
  keys. `index.json` lists the providers in registry order, which is also the
  detection order. The first entry of `documents` is the primary document.
- Built-in providers define only standard keys, because those are listed in
  `STANDARD_KEYS` order and the order of the `keys` object is not significant.
  A test enforces this.
- The loader rejects unknown fields, missing fields and wrong types, and names
  the file and field in the error.
- `notes` is an optional list of strings for readers, such as where a mapping
  comes from and what is unconfirmed. The loader ignores it.
- Files use the layout `json.dumps(indent=2, ensure_ascii=False)` produces,
  followed by a newline. A test enforces this.

An expression of `None` means "use the whole body". It is used for `text`
documents. For a `json` document it means the whole parsed body, which is
what `raw` returns.

### Validation

`ProviderSpec` validates itself when constructed or registered. Errors name
the offending field. Checks:

- `name` is non-empty.
- Every `keys` entry refers to a defined document.
- A key expression is a string or `None`. It is accepted on both `json` and
  `text` documents. On a `text` document `@` is the body string, so
  `first_ipv6(@)` can clean up a body such as `[2408::1]`.
- A document path can hold placeholders such as `{mac}`. Each one must be
  listed in the document's `params`, which maps it to the name of another
  `text` document. Unknown or non-text documents and dependency cycles are
  rejected.
- All `base_urls` use the `http` scheme.
- Every probe and document path starts with `/`.
- `auth` fields are complete and consistent.

## 6. Standard keys and mapping

Standard keys for v1:

`instance-id`, `instance-type`, `region`, `zone`, `private-ipv4`,
`private-ipv6`, `public-ipv4`, `public-ipv6`, `ipv6`, `hostname`, `image-id`

The IPv4 and IPv6 addresses are separate keys, so a caller always knows which
address family it gets. An IPv6-only instance has no value for the IPv4 keys,
and an IPv4-only instance has none for the IPv6 keys. Each case raises
`KeyNotAvailable`. "Private" means an address that is only routable inside
the cloud network, and "public" one that is reachable from the internet.
The `ipv6` key is the exception: it returns the first IPv6 address of the
primary interface and says nothing about its scope. It exists because some
clouds (Alibaba) do not say whether an IPv6 address is public or private, and
it is mapped on every provider so callers need no cloud-specific code. Prefer
`private-ipv6` or `public-ipv6` when the scope matters.

A provider may leave a key unmapped. A mapped key whose value is empty on
the instance also counts as unavailable. Both raise `KeyNotAvailable`.

Mappings, checked against each cloud's documentation (phase 5). The test
fixtures are derived from that documentation and have not yet been replaced
by captures from real instances:

| Key | amazon | microsoft | google | oracle | alibaba |
|---|---|---|---|---|---|
| instance-id | `instanceId` | `compute.vmId` | `id` | `id` | text document `instance-id` |
| instance-type | `instanceType` | `compute.vmSize` | `basename(machineType)` | `shape` | text document `instance/instance-type` |
| region | `region` | `compute.location` | `strip_zone_suffix(basename(zone))` | `canonicalRegionName` | text document `region-id` |
| zone | `availabilityZone` | `compute.zone` | `basename(zone)` | `availabilityDomain` | text document `zone-id` |
| private-ipv4 | text document `local-ipv4` | `network.interface[0].ipv4.ipAddress[0].privateIpAddress` | `networkInterfaces[0].ip` | VNIC document, `[0].privateIp` | text document `private-ipv4` |
| private-ipv6 | not exposed | `network.interface[0].ipv6.ipAddress[0].privateIpAddress` | `ipv6_private(networkInterfaces[0].ipv6s)` | VNIC document, `[0].ipv6Addresses[0]` | not mapped |
| public-ipv4 | text document `public-ipv4` | `network.interface[0].ipv4.ipAddress[0].publicIpAddress` | `networkInterfaces[0].accessConfigs[0].externalIp` | not exposed | text document `public-ipv4` |
| public-ipv6 | text document `ipv6` | `network.interface[0].ipv6.ipAddress[0].publicIpAddress` | `ipv6_public(networkInterfaces[0].ipv6s)` | not exposed | not mapped |
| ipv6 | text document `ipv6` | `first_ipv6([…ipv6.ipAddress[0].privateIpAddress, …ipv6.ipAddress[0].publicIpAddress])` | `first_ipv6(networkInterfaces[0].ipv6s)` | VNIC document, `[0].ipv6Addresses[0]` | `first_ipv6(@)` on text document `ipv6s`, path built from text document `mac` |
| hostname | text document `hostname` | `compute.osProfile.computerName` | `hostname` | `hostname` | text document `hostname` |
| image-id | `imageId` | `compute.storageProfile.imageReference.id`, or `image_urn(compute.storageProfile.imageReference)` for marketplace images | `image` | `image` | text document `image-id` |

Known gaps:

- OCI does not expose a public IP through IMDS, so `public-ipv4` and
  `public-ipv6` are unavailable there. No external service is called to work
  around this. The VNIC `ipv6Addresses` are documented as private, so they
  map to `private-ipv6`. IPv6-only VNICs reach IMDS at `[fd00:c1::a9fe:a9fe]`,
  which is the second base URL.
- AWS `private-ipv4` uses `local-ipv4`, not the identity document's
  `privateIp`, because `privateIp` holds the IPv6 address on an IPv6-only
  instance. EC2 has no private IPv6 address, so `private-ipv6` is unavailable.
  `public-ipv6` is the first IPv6 address of the primary interface.
- Google reports internal and external IPv6 addresses in the same
  `ipv6s` field, depending on the subnet's IPv6 access type. They are told
  apart by range: internal addresses are unique local (`fc00::/7`, Google uses
  `fd20::/20`) and external ones are global unicast (`2000::/3`, Google uses
  `2600:1900::/24`). The JSON shape of `ipv6s` (string or list, with or
  without a prefix length) is not confirmed on a real instance, so the helpers
  accept all of these.
- Alibaba reports IPv6 addresses at `network/interfaces/macs/<mac>/ipv6s` and
  does not say whether they are public or private. The `mac` document is
  fetched first and put into the path (document `params`). Only `ipv6` is
  mapped. `private-ipv6` and `public-ipv6` are unavailable. The documentation
  shows the value as an unquoted `[2408:...]`, so it is read as text and
  `first_ipv6` accepts brackets, quotes, commas and prefix lengths.
- Azure `ipv6` entries are only documented with `privateIpAddress`. The
  `publicIpAddress` path for IPv6 is assumed to mirror IPv4.
- `project-id` and `numeric-project-id` are mapped on Google only, from the
  `project` document (the recursive JSON view of `/computeMetadata/v1/project/`).
  They are not standard keys. The `instance` document stays first, so it is
  still the primary document.
- `architecture` is mapped on AWS only, from the identity document, and is not
  a standard key. Azure, Google, Oracle and Alibaba have no architecture field
  in their instance metadata (Google's `cpuPlatform` is a CPU vendor and
  model). A provider may map keys beyond the standard ones, and `keys` lists
  them after the standard keys.
- Azure reports an image ID only for images addressed by resource ID (custom
  or gallery images). Marketplace images have an empty ID, so `image-id` is
  their URN, `publisher:offer:sku:version`, built by `image_urn`. The parts are
  passed on as Azure returns them, apart from stripped white space. The
  version is `exactVersion`, which needs API version 2023-07-01 or later (the
  instance document uses 2025-04-07; the detection probe stays on 2021-02-01),
  or `version` if `exactVersion` is empty. `version` may be `latest`, which
  can name different images over time, so such a URN is not a stable
  identifier. An image with neither an ID nor all four parts is unavailable.
  `exactVersion` is documented for community and shared gallery images, and
  we have not seen it on a real Marketplace VM.
- Alibaba `public-ipv4` is the public address of the primary
  network interface. The `eipv4` path (an attached Elastic IP) is not mapped.
- Google `zone` and `region` values come from resource paths and need the
  helper functions below. An empty `hostname`, `image` or external IP is
  reported as unavailable.
- Some documents are plain text per path on AWS and Alibaba, and OCI keeps
  VNIC data on a separate endpoint. This is why the table names a document
  as well as an expression.

### Custom JMESPath functions

JMESPath has no string splitting. `functions.py` registers a small set of
helpers through `jmespath.Options(custom_functions=...)`:

- `basename(path)`: last `/` separated segment.
- `ipv6_private(value)` and `ipv6_public(value)`: the first unique local
  (`fc00::/7`) or global unicast (`2000::/3`) IPv6 address in a string or a
  list, without any prefix length. Google reports both kinds in one field.
- `first_ipv6(value)`: the first IPv6 address of any scope in a string or a
  list. Brackets, quotes, commas and prefix lengths are ignored.
- `image_urn(reference)`: the `publisher:offer:sku:version` URN of an Azure
  `imageReference` object, or null if any part is missing or empty. The
  version is `exactVersion`, else `version`.
- `strip_zone_suffix(zone)`: removes the trailing zone letter (for example,
  `us-central1-a` to `us-central1`).

These are the only logic that is not data. Add a helper only when a cloud's
response format needs one.

## 7. Authentication

| Provider | Request requirements |
|---|---|
| amazon | IMDSv2 token through `PUT`, fallback to IMDSv1 if the token request fails |
| microsoft | Header `Metadata: true` |
| google | Header `Metadata-Flavor: Google` |
| oracle | Header `Authorization: Bearer Oracle`, `/opc/v2/` paths |
| alibaba | Token flow with header `X-aliyun-ecs-metadata-token`, fallback to plain requests, address `100.100.100.200` |

These details come from provider documentation and the existing
`provider.py`. Phase 5 checked these against the provider documentation.

## 8. Detection

Ported from `provider.py` in cloud-registration-engine (GPL-3.0-or-later,
so the original copyright notice is kept on ported code). `check_dmi_files`
and `check_dmidecode` carry over almost unchanged. The rest changes as
follows:

- The three near-identical `check_*_imds` functions become one loop over
  `ProviderSpec` probes. A probe goes through the normal request path
  (headers and `auth` flow), not a bare `GET`. This matters on AWS: an
  IMDSv2-only instance answers an unauthenticated `GET` with `401`, so the
  probe must request a token first, as the original `check_aws_imds` does.
- The original base URLs move into the specs as data: Azure uses
  `169.254.169.254` and `[::ffff:169.254.169.254]`, Google tries
  `metadata.google.internal` before the IP addresses (then `169.254.169.254`,
  `fd20:ce::254` for IPv6-only instances, and `[::ffff:169.254.169.254]`), and
  AWS uses
  `169.254.169.254` and `[fd00:ec2::254]`.
- The original returns the string `"unknown"`. This package raises
  `ProviderNotDetected`.
- `requests` is replaced by `urllib`.
- The registration-engine logger is replaced by `logging.getLogger(__name__)`.
- Return annotations for the DMI and `dmidecode` checks become `str | None`.
  The original says `bool`.
- DMI is checked first. It takes microseconds, while each failed IMDS probe
  can wait out the timeout. The original probes IMDS first.
- Oracle and Alibaba are new. The original supports only three clouds.

Order:

1. If `CLOUD_METADATA_PROVIDER` is set, use it. The name must be registered.
2. Read DMI files (`sys_vendor`, `product_name`, `chassis_asset_tag`) and
   compare them with each spec's `dmi_match`. `DMI_DIR_PATH` overrides the
   directory, for tests.
3. If DMI identifies a provider, confirm with that provider's IMDS probes.
   If the probes fail, trust DMI and log a warning.
4. If DMI is inconclusive, probe every provider's IMDS in registry order.
5. If still unknown, try `dmidecode -s system-manufacturer`.
6. If nothing matches, raise `ProviderNotDetected`.

The result is cached for the life of the process.

## 9. Public API

```python
import cloud_metadata as cm

cm.detect_provider()                  # "amazon", "microsoft", ...
cm.get("private-ipv4")                  # str
cm.get("region", provider="google", timeout=5)
cm.query("compute.tags")              # JMESPath against the provider's primary document
cm.raw()                              # the provider's primary document, unevaluated
cm.keys()                             # standard keys the current provider supports
cm.get("key", api_version="v1")       # query, raw and identity take it too
cm.api_versions()                     # versions the service lists
cm.fetch("/path")                     # one path of the service, uncached
cm.identity("token", params={"audience": "..."})   # signed proof of identity
cm.identities()                       # identity names the current provider offers
cm.providers()                        # tuple of registered provider names
cm.register(spec, replace=False)      # add a provider at runtime
cm.unregister("name")                 # remove a provider
cm.clear_cache()                      # forget cached documents, tokens, detection
```

`get(key, *, provider=None, timeout=None)` and
`query(expression, *, document=None, provider=None, timeout=None)` take the
same options as the CLI. When `provider` is `None`, the detected provider is
used. When `timeout` is `None`, the default of 2 seconds is used.

### Registry

- Built-in providers are registered at import time, in a fixed order.
  Runtime registrations follow in registration order.
- `register()` validates the spec. A duplicate name raises `ValueError`
  unless `replace=True`.
- `register()` and `unregister()` clear the detection cache and the
  document cache.
- Primary document: the first document defined in the spec. `query()` and
  `raw` use it unless a document name is given.

### Errors

```
CloudMetadataError
  ProviderNotDetected
  KeyNotAvailable
  MetadataUnavailable      # IMDS unreachable, timed out, or returned an error
  DocumentNotFound         # no such document; also a KeyError
  InvalidExpression        # bad JMESPath; also a ValueError
  InvalidIdentityRequest   # bad identity name or parameter; also a ValueError
  InvalidPath              # bad path for fetch; also a ValueError
  InvalidApiVersion        # bad API version, or none for the provider; also a ValueError
```

### Identities

An identity is a request for something that proves who the instance is: a JWT
on Google, the signed identity document, PKCS7 and signature on AWS, the
attested document on Azure. It is not a document, for three reasons. It takes
caller-supplied parameters, so it cannot be a fixed path. Its answer depends on
the time of the request, so it must not be cached. And it is not read with
JMESPath, because it is a token or a signature.

Each identity has a `name`, a `path` and a list of `params`. A path can already
carry a query string (Azure: `?api-version=2025-04-07`), and the parameters are
appended to it with `?` or `&`, in the declared order. A parameter can be
`required`, can have a `default` and can list `choices`. Values are
percent-encoded, which includes an audience such as `https://example.com`.
`engine.fetch_identity` sends the request through `engine.request`, so the
provider's headers, base URL fallback and token flow apply.

The first identity is the default of `cm.identity()`. Errors:

- A provider with no identities, a 404 from the service (for example a Google
  instance without a service account) and an empty answer raise
  `KeyNotAvailable`.
- An unknown name, an unknown parameter, a missing required parameter, an empty
  value or a value that is not one of the choices raises
  `InvalidIdentityRequest`, before any request is sent.

The values are returned as the service sends them, without PEM wrapping.

### Fetch

`fetch(path)` is the escape hatch below `raw`: one request to an absolute path
on the metadata service, for entries that have no standard key and no document,
such as `/computeMetadata/v1/instance/disks/`. It goes through `engine.request`,
so the provider's headers, base URL fallback and token flow apply. It does not
use the document cache, it does not parse the answer, and it returns the
stripped body, which can be empty. A 404 raises `KeyNotAvailable`. The path must
start with `/` and have only printable ASCII characters and no spaces, which
keeps a value from breaking the request line. Anything else raises
`InvalidPath` before a request is sent.

### API versions

A provider with a versioned service has an `api_version` field: a `default`
and a `versions` listing (`path`, and `format` `lines` or `json`, where `json`
also names the `field` that holds the list). Paths of documents and identities
write the version as the reserved placeholder `{api_version}`, for example
`/computeMetadata/{api_version}/instance/?recursive=true` or
`/metadata/instance?api-version={api_version}`. A path that uses it in a
provider with no `api_version` is a validation error, and `api_version` cannot
be the name of a `params` entry. Probes, the AWS token path and the Azure probe
stay fixed, because they only confirm the service.

The version is the caller's `api_version`, or the default. It may have only
letters, digits, `.`, `_` and `-`, so it cannot change the path or the query.
It is not checked against the listing, which would cost a request on every
run, and the service rejects a version that it does not know. The document
cache is keyed by provider, document and version, so asking for two versions in
one process does not mix them. `fetch` takes a full path and has no version.

`api_versions()` fetches the listing: the lines of the body (a trailing `/` is
dropped) or the strings in the JSON field, in the order of the service. Azure's
list can omit its newest versions. A provider with no `api_version` raises
`KeyNotAvailable` for the listing and `InvalidApiVersion` for a version.
Google, Amazon and Microsoft have it. Oracle and Alibaba do not, until their
version behaviour is checked. Azure keys assume a recent version, so an old one
can leave a key unavailable.

### Formatting

`cloud_metadata.formatting` renders names and values for the command and for
wrappers. `render(pairs, fmt, prefix=False)`: `text` is the bare values (or
`name: value` with `prefix`), `json` is an object indented by two spaces and
`xml` is one `<name>value</name>` element per line, escaped and without a root.
An XML name must be a valid ASCII element name. `render_list(values, fmt,
name)` does the same for a list. The CLI `--format` uses it for `get`, `fetch`,
`identity`, `keys` and `versions`. `query` and `raw` only choose between `text`
(a string as it is, anything else as JSON) and `json` (always JSON), because
there is no one way to write arbitrary JSON as XML.

## 10. CLI

```
cloud-metadata get <key> [--provider P] [--timeout N]
cloud-metadata provider
cloud-metadata keys
cloud-metadata query '<jmespath>' [--document NAME]
cloud-metadata raw [--document NAME]
cloud-metadata fetch <path>
cloud-metadata identity <name> [--param KEY=VALUE]...
cloud-metadata versions
```

`get`, `query`, `raw` and `identity` take `--api-version V`. `get`, `fetch`,
`identity`, `keys` and `versions` take `--format text|json|xml`, and `query`
and `raw` take `--format text|json`.

- Output is the bare value on stdout, so it works in shell substitution.
- Messages go to stderr.
- The CLI only knows built-in providers.

| Exit code | Meaning |
|---|---|
| 0 | Success |
| 2 | Provider not detected or unknown name |
| 3 | Key not available |
| 4 | IMDS failure |

(Argparse usage errors also exit with 2, its default. An invalid JMESPath
expression (`InvalidExpression`) and an unknown `--document` name
(`DocumentNotFound`) are treated as usage errors and also exit with 2, and so
is a bad identity name or parameter (`InvalidIdentityRequest`) or a bad `fetch`
path (`InvalidPath`) or API version (`InvalidApiVersion`). `versions` for a
provider with no API versions is `KeyNotAvailable` (3). Any
other `CloudMetadataError` exits with 1. The CLI does not catch a bare
`KeyError` or `ValueError`, so a bug shows as a traceback.)

`get` prints strings as they are. `query` and `raw` print strings as they are
and everything else as JSON; a `query` that matches nothing prints `null`.
`--provider` skips detection and takes precedence over
`CLOUD_METADATA_PROVIDER`. `--timeout` takes seconds greater than 0.

## 11. Quality and tooling

- Build: `pyproject.toml` with the `poetry-core` backend (`>=1.8.1`, the
  version in SLE 15 SP7), and `[tool.poetry.scripts]` for the CLI. The
  metadata is in `[tool.poetry]` and not in the PEP 621 `[project]` table,
  because poetry-core 1.8.1 ignores that table. The dev tools are in
  `[tool.poetry.group.dev.dependencies]` for the same reason. A test fails if
  `[project]` or `[dependency-groups]` is added, and CI builds the package
  with poetry-core 1.8.1. Newer poetry-core releases read the same layout.
- Python: `>=3.11`.
- Lint and format: ruff, `target-version = "py311"`, `line-length = 88`.
  Rules selected: `E`, `F`, `I`, `UP`, `B`, `SIM`, `D`, `PL`, `RUF`, `S`, `PT`,
  `C4`, `RET`, `PIE`, `TC`, `FBT`.
- `S310` is ignored narrowly in `_http.py`, because the opener is only called
  on URLs whose `http` scheme has been checked there.
- Under `tests/`, `D`, `S101` and `PLR2004` are ignored.
- Tests: pytest. Mock the `urllib` opener used by `_http.py` and use a
  temporary directory for DMI files. No network access in the test suite.
- Type checking: `mypy --strict` over `src/`, with `types-jmespath` for the
  stubs of `jmespath`. `make typecheck` runs it.
- Gates: `ruff check`, `ruff format --check`, `mypy`, `pytest`, `poetry build`. A
  `Makefile` target `check` runs them, and a GitHub Actions workflow runs it
  on every pull request. Both exist from phase 1.
- Licence: GPL-3.0-or-later with the SUSE copyright header on each source
  file, because the detection code derives from GPL-3.0-or-later code.

### 11.1 Releases

A release is a tag on `main`; no step is manual after the tag.

- `bump-my-version` changes the version in `pyproject.toml`,
  `src/cloud_metadata/__init__.py` and both spec files. It does not commit or
  tag. The `.changes` entries are written by hand.
- Pushing `vX.Y.Z` runs two workflows. `.github/workflows/publish.yml` runs
  `make check`, builds the sdist and wheel, runs `twine check --strict` and
  publishes them on PyPI. `.github/workflows/release.yml` runs `make go-check`
  and runs goreleaser (`.goreleaser.yaml`), which builds the static Go binary
  for Linux and macOS on amd64 and arm64 and publishes the archives and
  `checksums.txt` on a GitHub release.
- Both workflows fail if the tag, `__version__` and the `pyproject.toml`
  version differ.
- PyPI uses trusted publishing (OIDC) from the `pypi` environment of
  `publish.yml`, so the repository holds no API token. This is configured once
  in the PyPI project settings.
- The tag `go/vX.Y.Z` on the same commit makes the Go module installable with
  `go install`, because the module is in the `go/` subdirectory. No workflow
  runs for it, and goreleaser ignores it (`git.ignore_tags`).

## 12. Packaging

SUSE multibuild Python spec, `python-cloud-metadata.spec`:

- `%python_subpackages` generates the per-flavour packages.
- The package requires Python 3.11 or later. The spec takes the SLE 15 Python
  module set with `%{?sle15_python_module_pythons}`, then drops older
  flavours with per-package `skip_python2`, `skip_python38`, `skip_python39`
  and `skip_python310` macros. On SLE 15 it also skips the unversioned
  `python3` flavour, which is Python 3.6 there. Newer flavours (3.11 and
  later) stay in the default build set of the build project.
- BuildRequires: `%{python_module pip}`, `%{python_module poetry-core >= 1.8.1}`,
  `%{python_module jmespath}`, and `%{python_module pytest}` for `%check`.
- Build with `%pyproject_wheel`, install with `%pyproject_install`.
- The CLI uses `update-alternatives` through `%python_clone` and
  `%python_install_alternative`, so `/usr/bin/cloud-metadata` works with
  any installed flavour.
- `%check` runs the test suite with no network. The sdist includes `tests/`
  for this.
- `/usr/bin/gcemetadata` is a second alternative (see section 17). The package
  provides `gcemetadata` and obsoletes `python-gcemetadata`, the older package
  that has no flavours. That name is written `python%{nil}-gcemetadata`,
  because `%python_subpackages` would otherwise turn it into the name of a
  flavour. The man page, `man/gcemetadata.1`, is in the sdist and the same file
  in every flavour.

A real build needs a SUSE build host (`osc build` or `rpmbuild`). The spec
has **not been built or linted** yet: the machine it was written on has no
`rpmbuild`, `rpmspec` or `rpmlint`. The macro usage follows the
python-rpm-macros documentation. Build it with `osc build` and run `rpmlint`
on the result before relying on it.

`python-cloud-metadata.changes` is the changelog for OBS builds. The spec has
no `%changelog` section, as is usual for SUSE packages.

### Native package

`cloud-metadata.spec` packages the Go version (section 16) as `cloud-metadata`.
It is a plain spec with no `golang-packaging` macros:

- `BuildRequires: golang(API) >= 1.22`, the version in `go/go.mod`.
- `Source0` is a git archive of the tree and `Source1` is `vendor.tar.xz`, the
  Go modules, so that the build needs no network. Make both with
  `go/scripts/make-rpm-sources.sh [DIR]`. The output is reproducible: the same
  commit and Go give the same files.
- `%build` runs `go build` with `-mod=vendor`, `GOTOOLCHAIN=local` and
  `CGO_ENABLED=0`. `%check` runs `go test ./...`.
- The binary is built as PIE, which is SUSE's hardening default. Unlike the
  container build, such a binary is **not** static: it needs the dynamic
  loader and so a libc. That is fine on a host, and it does not run in an
  image without libc, which is why `go/Containerfile` builds without PIE.
- The license is `GPL-3.0-or-later AND Apache-2.0 AND BSD-3-Clause`, because of
  `go-jmespath` and `golang.org/x/exp`. Their license files are shipped with
  `%license`.

The two packages ship the same `/usr/bin/cloud-metadata`, so they conflict.
`cloud-metadata` has `Conflicts: cloud-metadata-python`, and every Python
flavour has `Provides: cloud-metadata-python` and `Conflicts: cloud-metadata`.
The Python flavours must not conflict with each other, so none of them
conflicts with `cloud-metadata-python`. `tests/test_packaging.py` checks this
and that both specs have the version of `pyproject.toml`, that the Go version
in the spec matches `go.mod`, and that the spec and the script name the
sources alike.

**Not built or linted.** There is no `rpmbuild`, `rpmspec` or `rpmlint` on the
machine that this was written on. What was checked: the shell sections of the
spec (`%prep`, `%build`, `%install`, `%check`) ran from the generated sources
with the macros expanded by hand, `go test` passed in `%check`, the build
worked with no module cache and no network, and every `%files` entry exists.
Not checked: that rpm accepts the spec, `golang(API)` as a provide of the Go
package on SLE and Leap, that `%python_subpackages` leaves `Conflicts:
cloud-metadata` and `Provides: cloud-metadata-python` as they are in each
flavour, the rpmlint output, and an install of both packages on one system.
Build both with `osc build` and fix what turns up.

## 13. Implementation phases

The commit-level breakdown, with one pull request per phase, is in
[`PLAN.md`](PLAN.md).

| # | Phase | Done when |
|---|---|---|
| 1 | Design doc and scaffold: `pyproject.toml`, ruff and pytest config, empty package, Makefile and CI | `poetry build` and `ruff check` pass, and CI is green |
| 2 | `_spec.py` with validation, `_http.py`, `errors.py` | Tests cover URL building (IPv4, IPv6, DNS), scheme rejection and validation errors |
| 3 | Engine: auth flow, fetch, cache, JSON and text formats | AWS and Alibaba token flows pass with a mocked opener |
| 4 | Registry and detection | Tests cover each cloud's DMI, IMDS confirm and fallback, `dmidecode`, unknown and cache invalidation |
| 5 | Five provider modules, JMESPath helpers and fixtures | Every standard key resolves per fixture, and missing-key cases are asserted |
| 6 | Public API and CLI | CLI tests check output and exit codes |
| 7 | Extensibility test: `register()` a fake provider at runtime | It is detected and queried with no engine change |
| 8 | Coverage report and Python version matrix in CI | All gates green on Python 3.11 to 3.13 |
| 9 | README and multibuild spec | A clean venv install passes a smoke test. `osc build` and `rpmlint` are clean (pending a SUSE build host) |

## 14. Risks

| Risk | Mitigation |
|---|---|
| IMDS response shapes are unverified | Build fixtures from each cloud's documentation, and replace them with real captures when instances are available |
| OCI has no public IP in IMDS | Report `KeyNotAvailable` and document it |
| AWS IMDSv2 hop limit blocks tokens in containers | Raise `MetadataUnavailable` with a message that names the hop limit |
| Failed probes wait for the timeout | DMI-first ordering, a `--timeout` option and a 2-second default |
| Python interpreter size in minimal images | State it in the README. The Go port in `go/` (section 16) is a static binary |
| Multibuild spec cannot be built without SUSE tooling | Lint with `rpmlint`, and say the build is untested if no host is available |

## 15. Open items

- Build the spec with `osc build`, run `rpmlint`, and fix what they report.
  Confirm that the flavour selection in section 12 gives exactly the
  Python 3.11 and later flavours on SLE 15 SPx, Leap and Tumbleweed.
- Replace the documentation-derived test fixtures with captures from real
  instances (section 14).
- Confirm the Google `ipv6s` JSON shape with a capture from an instance that
  has IPv6.
- Confirm the Alibaba `ipv6s` response format with a capture from an instance
  that has IPv6.
- Check `public-ipv4` for Alibaba on an instance with an Elastic IP, to confirm
  that `public-ipv4` is the right path (section 6).

## 16. Go port

`go/` is a Go implementation of the command line tool, for minimal container
images that have no Python interpreter. It covers the CLI only: `get`,
`provider`, `keys`, `query`, `raw`, `fetch`, `identity` and `versions`, with the
same exit codes, `--api-version` and `--format`. There is no
Go library API and no `register()`. It has its own RPM, `cloud-metadata.spec`.

### Layout

```
go/
  Containerfile          the container image (see "Container image")
  cmd/cloud-metadata/    main
  internal/
    cli/        argument parsing and help text (argparse's), commands, exit codes
    detect/     override, DMI files, metadata probes, dmidecode if on PATH
    engine/     base URLs, token flow, documents, key resolution
    functions/  the custom JMESPath functions, and keys/values/merge/to_string
    httpx/      http-only client, no proxy from the environment
    spec/       provider types, the loader and validation, the registry
    pycompat/   the Python behaviours that show in the output
    errs/       the error kinds that the exit codes come from
    nettest/    in-memory network and scenarios, for tests
  scripts/      sync-data.sh and the generators for the test corpora
```

The Go code follows the Python modules one for one. State that the Python
code keeps in module globals (the working base URL, the session token, the
documents) lives in an `Engine` value.

### Shared provider data

The providers are the JSON files in `src/cloud_metadata/providers/data`. The
Go tool embeds a copy in `go/internal/spec/data`, because `go:embed` cannot
reach outside the module. After changing the originals, run
`go/scripts/sync-data.sh`. The `spec` tests fail if the copy is out of date or
if `StandardKeys` differs from `STANDARD_KEYS`.

### Dependencies

One: [`go-jmespath`](https://github.com/jmespath-community/go-jmespath)
(Apache-2.0), pinned in `go/go.mod`. It follows the JMESPath Community
dialect, which is not the dialect of the Python `jmespath` package.

### Tests

The Go tests do not need Python and do not use the network. They compare the
Go tool with the Python tool through corpora that Python generated and that
are committed under `testdata/`:

| Generator (`poetry run python go/scripts/...`) | Corpus | What it compares |
|---|---|---|
| `gen_pycompat_corpus.py` | `pycompat` | repr, quoting, `json.dumps` output |
| `gen_functions_corpus.py` | `functions` | about 4,400 expression results |
| `gen_cli_corpus.py` | `cli` | stdout, stderr and exit status of about 390 command lines |

The CLI corpus covers usage errors and help text at terminal widths from 11 to
200, every standard key and document of every provider, token and hop limit
failures, base URL fallback, detection and the override.

A corpus that is out of date would let the Go tests pass against old
expectations, so `tests/test_go_corpora.py` rebuilds each corpus in memory and
fails if the committed file differs. It runs with the normal Python tests. If
it fails, run the generator that the message names and review the diff: a
changed expectation is a changed behaviour. The test skips where `go/` is not
present (an sdist, so the RPM `%check`), and it skips the CLI corpus on a
Python minor version other than the one in the file, because argparse lays out
usage and help differently from one minor version to the next. The text of a
connection error and of a JSON or JMESPath syntax error differs between the
two HTTP and JSON libraries, so the CLI test cuts those parts off on both
sides (`normalize` in the corpus).

The sandbox that these tests were written in refuses loopback connections to
ephemeral ports, so no test starts a server. `nettest` serves handlers on
named addresses over `net.Pipe`, and `nettest.Scenario` replays a fake service
that is described as data, with the rules of `FakeImds` in
`tests/conftest.py`.

The race detector and `govulncheck` have been run and are clean. No Go linter
such as `staticcheck` has been run.

### Checks and CI

`make go-check` runs `gofmt`, `go vet` and `go test`. `make go-race` adds the
race detector, which needs gcc and the race runtime (on openSUSE the
`go1.27-race` package, or the official Go tarball). `make go-vuln` runs
`govulncheck`, `make go-build` makes the static binary, `make image` builds the
container image with podman or docker, and `make rpm-sources` makes the RPM
sources. `make check-all` runs the Python and the Go checks.

`.github/workflows/ci.yml` has four jobs:

| Job | What it does |
|---|---|
| `check` | The Python gates on Python 3.11 to 3.13. This includes the tests that the Go test corpora and the RPM specs are up to date. |
| `go` | `make go-check`, the race detector, `govulncheck` and a static build, which fails if the binary needs a dynamic loader. |
| `image` | Builds the container image and runs it: help, a key list, exit statuses 3 and 2, and the user. It needs `go` to pass first. |
| `rpm-sources` | Makes the RPM sources twice and compares them. It does not build the RPM. |

**The workflow has not run.** It was checked as YAML, and the shell of each step
was run locally (the Make targets, the static check, the exit statuses), but
not on GitHub. Things that may need a fix on the first run: `govulncheck` is
installed at `@latest`, not a pinned version; `check` runs the corpus tests on
Python 3.11 and 3.12, but only the CLI corpus was ever compared on 3.13 (it is
skipped on other versions) and the other two only ran there; and `image` has
never built the image.

### Differences from the Python tool

Everything in the CLI corpus is identical. These are not, because the Go
JMESPath library works differently from the Python one:

- **Object order.** Python keeps the order of the document. A Go map has none.
  An object that comes from the document is written in document order,
  because its key order is recorded by identity when it is decoded, and so are
  the results of `keys`, `values`, `merge` and `to_string`. Two cases cannot
  be fixed without changing the library: an object that an expression builds,
  such as `{b: x, a: y}`, is written with sorted keys, and the object wildcard
  `*` (for example `query '*'`) returns its values in a different order on
  every run. Use an explicit path or `values(@)` where the order matters.
- **Whole-number floats.** `query` and `get` write `2.0` as `2`, because the
  library needs a `float64` for every number. `raw` does not use the library
  and writes `2.0`. A number such as `1.50` is written as `1.5` by both.
- **Large integers.** An integer beyond 2^53, such as the 19-digit ID of a
  Google instance, is kept exact and printed exactly. Selecting it works, and
  so do `type`, `to_number` and `to_string`. Arithmetic or a comparison on it
  does not.
- **More functions.** `query` also accepts the Community functions that Python
  rejects, such as `split`, `lower`, `upper`, `trim`, `replace` and `zip`.
- **Terminal width.** The width for help and usage text is `COLUMNS`, then the
  size of the terminal on stdout, then 80, as in Python. It is not looked up on
  platforms without a Unix terminal.
- **Timeouts.** `--timeout` limits a whole request in Go. In Python it limits
  each socket operation.

### Container image

`go/Containerfile` builds a minimal image: a Go builder stage, then the static
binary on `registry.suse.com/bci/bci-micro:15.7`, which SUSE describes as the
image for deploying static binaries. The build context is `go/`:

```
podman build -t cloud-metadata -f go/Containerfile go
podman run --rm --network host cloud-metadata provider
```

- The builder is `registry.suse.com/bci/golang:1.27`, the Go version that the
  tests ran with. Both images are build arguments (`GO_IMAGE`, `BASE_IMAGE`).
  The tags were checked against the registry's tag list.
- The build uses the Go from the builder image (`GOTOOLCHAIN=local`), a
  read-only module cache check (`-mod=readonly`) and `CGO_ENABLED=0`. It fails
  if the binary needs a libc, because the final image has none.
- The binary is the same for a given source tree: building it from the full
  tree and from the context that `.dockerignore` leaves gave the same SHA-256.
- The image runs as the numeric user `65534`, which needs no entry in
  `/etc/passwd`. The DMI files that detection reads are mode 0444 in the
  kernel, as far as the kernel source shows (not checked on a machine with
  DMI), and the metadata services need no privileges.
- The entry point is `/usr/bin/cloud-metadata`, and the default argument is
  `--help`.

What a container needs:

- **AWS.** With IMDSv2 and a hop limit of 1, the token response does not reach
  a container on a bridge network, and the request times out. The tool says so
  in its error message. Set `HttpPutResponseHopLimit` to 2 on the instance,
  allow IMDSv1, or use host networking.
- **Detection.** It reads `/sys/class/dmi/id`, so the container must see the
  host's sysfs. If it does not, detection probes each provider's metadata
  service in turn, and every failed probe waits for the timeout. Set
  `--provider` or `CLOUD_METADATA_PROVIDER` where the cloud is known.
- **No `dmidecode`.** The image does not have it, so that last detection step
  does nothing.
- **No proxy.** Proxy variables are ignored, as in the Python tool.

**Not verified.** There is no container runtime on the machine that this was
written on, so the image has not been built or run. What was checked: the
stages' commands ran on a copy of the build context, the resulting binary is
static, and it ran correctly in a root directory that holds nothing but the
binary and a DMI file (no libc, no `/etc`). Not checked: the builder and base
image names beyond the registry's tag list, `ldd` in the builder image, whether
the DMI files are visible and readable inside a container, and behaviour on a
real cloud. Build the image, run `provider` and `get region` on each cloud, and
fix what turns up before relying on it.

## 17. The gcemetadata command

`cloud_metadata.compat.gcemetadata` is a drop-in for the older gcemetadata tool
for Google Compute Engine, for systems whose scripts use it. It is the Python
package only. `compat/_gce.py` holds the tree and the rules, and
`compat/gcemetadata.py` the command line and the output.

**Why a port and not the standard keys.** The old tool makes one option of every
leaf of the directory listings of the server and prints the raw value of a
path. cloud-metadata reads one recursive JSON document, whose names differ
(`machineType`, `networkInterfaces`), so mapping them back would be a guess. The
wrapper walks the listings like the old tool and reads each path with
`engine.request`, so it uses the headers, the server addresses and the proxy
handling of cloud-metadata. `cm.api_versions()` and `cm.identity()` answer
`--listapis`, `--api` and `--identity`.

**What is kept.** The output is the goal, so the rules that decide it are ported
as they were: which entry wins when a name is used twice, the numbers that
`--diskid`, `--licenseid`, `--netid` and `--subnetid` set, the order of the
options, the values that are not stripped, `unavailable` for an empty value,
XML that is not escaped, and the default dump. The dump of a real instance is
reproduced exactly, including that `id` is the license and the `type` of a
network interface is the one of the disk.

**What is changed.** Only what stopped the old tool with a Python error:
`-a` without a value; the `except` clause that named a class that does not exist
(so an unknown name was a crash and not `Error:`); an empty or missing listing;
the numbers of ten or more (the tree was keyed by the first character of the
number); a subnet that is not there; a file that cannot be opened. Messages
go to stderr, and `--version` is the version of the package and works without a
server. The wrapper waits five seconds for a request, because the default of
two would turn a slow answer into `unavailable`, and the old tool waited twenty.

**One thing that is not the old behaviour.** An access config with the same
number as its network interface is merged into the interface, and the others
are subnets. For the network interface 1 that makes the access config 0 a
subnet, as in the old tool. That is probably not what its author meant, and it
is kept.

**How it is tested.** `tests/fixtures/gcemetadata/` has a tree and the output of
the default dump. Both were made from a real instance, with the values replaced.
`tests/gce_fake.py` serves the tree to the wrapper and to the old library. If the
old checkout is found (next to this one, or in `GCEMETADATA_OLD`), the same
command lines run through both tools and the standard output, standard error
and exit status must be the same.

