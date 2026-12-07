# cloud-metadata

[![CI](https://github.com/smarlowucf/cloud-metadata/actions/workflows/ci.yml/badge.svg)](https://github.com/smarlowucf/cloud-metadata/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/cloud-metadata.svg)](https://pypi.org/project/cloud-metadata/)
[![Python versions](https://img.shields.io/pypi/pyversions/cloud-metadata.svg)](https://pypi.org/project/cloud-metadata/)
[![License: GPL v3+](https://img.shields.io/badge/license-GPL--3.0--or--later-blue.svg)](LICENSE)

**One metadata tool for every cloud. Same command, same keys, same exit
codes.**

If you run workloads on more than one cloud, you know the problem: AWS, Azure,
Google Cloud, Oracle Cloud and Alibaba Cloud each expose instance metadata
through a different URL, different headers, a different token scheme and a
different JSON layout. Every script that needs the region or the private IP
address ends up with a branch per cloud.

`cloud-metadata` removes those branches. It detects the cloud it is running
on and returns the same standard keys with the same syntax everywhere:

```
$ cloud-metadata provider
amazon
$ cloud-metadata get region
eu-central-1
$ cloud-metadata get private-ipv4
10.0.1.25
$ cloud-metadata keys
instance-id
instance-type
region
zone
...
```

The identical script gives you the identical answer on an EC2 instance, an
Azure VM, a Compute Engine VM, an OCI instance or an Alibaba ECS instance:

```
region=$(cloud-metadata get region) || exit 1
```

*The output above is example output, not a recording.*

## Why use it instead of curl?

- **Built for multi-cloud.** One command and one Python API cover five clouds.
  Your provisioning scripts, health checks, log shippers and agents need no
  per-cloud code.
- **Auto-detection.** It reads the DMI data, confirms it against the
  metadata service and falls back to probing. You can also set
  `CLOUD_METADATA_PROVIDER` when you know the cloud.
- **The protocol details are handled.** That means the session tokens that AWS
  (IMDSv2) and Alibaba use and the request headers that Azure, Google and
  Oracle require. Metadata requests
  never go through a proxy from the environment.
- **Standard keys.** `instance-id`, `region`, `zone`, `private-ipv4`,
  `public-ipv6` and so on mean the same on every cloud.
- **Escape hatches.** `fetch` requests any path of the metadata service. When
  a standard key is not enough, `query` runs a
  [JMESPath](https://jmespath.org/) expression against the cloud's own
  metadata document, and `raw` prints it unchanged.
- **Identity tokens.** `identity` asks the metadata service for a signed proof
  of identity: a JWT on Google, the signed identity document on AWS, the
  attested document on Azure.
- **Scripting friendly.** The value is printed alone on stdout, messages go to
  stderr, and exit codes tell "not on a cloud" from "key missing" from
  "metadata service down".
- **Extensible.** A cloud is one JSON file. You can also register your own
  provider at runtime.

## Supported clouds

| Provider name | Cloud | Authentication handled |
|---|---|---|
| `amazon` | AWS EC2 | IMDSv2 session token |
| `microsoft` | Azure | Request header |
| `google` | Google Compute Engine | Request header |
| `oracle` | Oracle Cloud Infrastructure | Request header |
| `alibaba` | Alibaba Cloud ECS | Session token |

## Python or Go: which one to install

The repository has two implementations of the same command line tool. They
read the same provider tables and use the same commands, flags and exit codes.

| | Python package | Go binary |
|---|---|---|
| Command line tool | Yes | Yes |
| Python API | Yes | No |
| Needs a Python interpreter | Yes (3.11 or later) | No, it is a static binary |
| Best for | Python tooling, scripts on hosts that already have Python | Minimal hosts and container images |
| Where to get it | [PyPI](https://pypi.org/project/cloud-metadata/) (source in `src/cloud_metadata/`) | [GitHub Releases](https://github.com/smarlowucf/cloud-metadata/releases) (source in `go/`) |

Pick the Python package if you want to call it from Python or the host already
has Python. Pick the Go binary if you want a single file with no runtime. The
two are tested against each other, but a few results differ, mostly the order
of keys in objects that a JMESPath expression builds. `DESIGN.md` section 16
lists the differences.

## Install

### Python package

The package is on [PyPI](https://pypi.org/project/cloud-metadata/). Python 3.11
or later is required. `jmespath` is the only dependency.

```
pip install cloud-metadata
```

If you only need the command line tool, `pipx` keeps it out of your system
Python:

```
pipx install cloud-metadata
```

To upgrade, run `pip install --upgrade cloud-metadata` (or
`pipx upgrade cloud-metadata`).

### Go binary

Download the archive for your system from
[GitHub Releases](https://github.com/smarlowucf/cloud-metadata/releases). There
are builds for Linux and macOS on amd64 and arm64, named
`cloud-metadata_<version>_<os>_<arch>.tar.gz`, and a `checksums.txt` to verify
them. Each archive holds the static binary, `LICENSE` and `README.md`.

With a Go toolchain (1.22 or later), you can also install it from source:

```
go install github.com/smarlowucf/cloud-metadata/go/cmd/cloud-metadata@latest
```

To build a static binary into `dist/cloud-metadata` from a checkout:

```
make go-build
```

### Container image

`go/Containerfile` packages the Go binary on SUSE's `bci-micro` image:

```
podman build -t cloud-metadata -f go/Containerfile go
podman run --rm --network host cloud-metadata get region
```

On AWS, a container needs an IMDS hop limit of 2 or host networking.

### SUSE distributions

RPM packages are built on OBS in the
[Cloud:Tools:CI](https://build.opensuse.org/project/show/Cloud:Tools:CI)
project. Add the repository for your distribution, then install either the Go
binary (`cloud-metadata`) or the Python package (`python3*-cloud-metadata`).
The two packages install the same `/usr/bin/cloud-metadata`, so install only
one of them. See [Packaging](#packaging).

openSUSE Tumbleweed:

```
zypper addrepo https://download.opensuse.org/repositories/Cloud:Tools:CI/openSUSE_Tumbleweed/Cloud:Tools:CI.repo
zypper refresh
zypper install cloud-metadata            # Go binary
zypper install python313-cloud-metadata  # or the Python package (also python314)
```

openSUSE Leap 16.0 and SUSE Linux Enterprise Server 16.0:

```
zypper addrepo https://download.opensuse.org/repositories/Cloud:Tools:CI/16.0/Cloud:Tools:CI.repo
zypper refresh
zypper install cloud-metadata            # Go binary
zypper install python313-cloud-metadata  # or the Python package
```

SUSE Linux Enterprise Server 15 SP7:

```
zypper addrepo https://download.opensuse.org/repositories/Cloud:Tools:CI/SLE_15_SP7/Cloud:Tools:CI.repo
zypper refresh
zypper install cloud-metadata            # Go binary
zypper install python311-cloud-metadata  # or the Python package
```

## Command line

```
cloud-metadata get <key> [--api-version V] [--format F] [--provider P] [--timeout N]
cloud-metadata provider [--timeout N]
cloud-metadata keys [--format F] [--provider P] [--timeout N]
cloud-metadata query '<jmespath>' [--document NAME] [--api-version V] [--format F] [--provider P] [--timeout N]
cloud-metadata raw [--document NAME] [--api-version V] [--format F] [--provider P] [--timeout N]
cloud-metadata fetch <path> [--format F] [--provider P] [--timeout N]
cloud-metadata identity <name> [--param KEY=VALUE]... [--api-version V] [--format F] [--provider P] [--timeout N]
cloud-metadata versions [--format F] [--provider P] [--timeout N]
cloud-metadata --version
```

- `get` prints one standard key.
- `provider` prints the detected provider name.
- `keys` prints the standard keys the provider supports.
- `query` evaluates a JMESPath expression against a metadata document. `raw`
  prints the document unchanged.
- `fetch` requests one path of the metadata service, see below.
- `identity` requests a signed proof of identity, see below.
- `versions` prints the API versions that the metadata service lists.
- `--api-version` picks the API version of the metadata service, see below.
- `--format` picks the output format, see below.
- `--provider` skips detection. `--timeout` is in seconds (default 2).
- `--version` prints the version, for example `cloud-metadata 1.1.0`. The
  Python and Go tools report the same version for the same release.

Strings are printed as they are. Other values from `query` and `raw` are
printed as JSON. Messages go to stderr.

### API version

Google, AWS and Azure have versioned metadata services, and `--api-version`
chooses the version that `get`, `query`, `raw` and `identity` use. The default
is `v1` on Google, `latest` on AWS and `2025-04-07` on Azure. `versions` asks
the service which versions it lists (some services leave out their newest).

```
cloud-metadata versions --provider google
cloud-metadata get project-id --provider google --api-version beta
```

A version can have only letters, digits, `.`, `_` and `-`, so it cannot change
the path. The service rejects a version that it does not know. A version on a
provider with no API versions (Oracle, Alibaba) is a usage error (exit 2), and
`versions` there is "key not available" (exit 3). On Azure an old version has
fewer fields, so some keys can be unavailable with it. `fetch` takes a full
path, so it has no `--api-version`.

### Format

`--format` is `text` (the default), `json` or `xml`.

| Format | `get`, `fetch`, `identity` | `keys`, `versions` |
|---|---|---|
| `text` | the bare value | one value per line |
| `json` | `{"name": "value"}`, indented by two spaces | an array of strings |
| `xml` | `<name>value</name>`, with `&`, `<` and `>` escaped | one `<key>` or `<version>` element per line |

The name is the key for `get`, the identity name for `identity` and `value` for
`fetch`. XML has no root element. `query` and `raw` take `text` and `json`:
`text` prints a string as it is, and `json` prints every value as JSON,
so a string is quoted.

### Fetch

`fetch` is for entries that no standard key or document covers. The path
comes after the base URL, so it includes the version prefix, and it can have a
query string. The provider's headers, base URL fallback and token flow apply.

```
cloud-metadata fetch /computeMetadata/v1/instance/disks/ --provider google
cloud-metadata fetch '/latest/meta-data/instance-id' --provider amazon
```

The answer is stripped of surrounding whitespace, never cached and can be
empty. A path that does not start with `/` or has a space or a character that
is not printable ASCII is a usage error (exit 2). A 404 from the service is
"key not available" (exit 3).

### Identity

| Provider | Identity | Parameters |
|---|---|---|
| `google` | `token`: a JWT for the default service account | `audience` (required), `format` (`standard` or `full`, default `standard`), `licenses` (`TRUE` or `FALSE`, default `FALSE`) |
| `amazon` | `document`, `pkcs7`, `signature`, `rsa2048` | none |
| `microsoft` | `attested`: the signed attested document | `nonce` (optional) |

`oracle` and `alibaba` offer no identity.

```
cloud-metadata identity token --provider google --param audience=https://example.com
cloud-metadata identity attested --param nonce=1234567890
```

The answer is printed as the service sends it, so the AWS `pkcs7` has no PEM
header lines. It is never cached: every call makes a request. Parameter values
are percent-encoded. A `licenses` value only has an effect with `format=full`.

| Exit code | Meaning |
|---|---|
| 0 | Success |
| 2 | Provider not detected or unknown name, or a usage error |
| 3 | Key not available |
| 4 | The metadata service failed, timed out or cannot be reached |

## The gcemetadata command

The Python package also installs `gcemetadata`, a drop-in for the older
[gcemetadata](https://github.com/SUSE/Enceladus) tool for Google Compute
Engine. It takes the same options and prints the same output, but reads the
metadata through cloud-metadata. Installing the package replaces the old
`python-gcemetadata` package. The Go binary has no `gcemetadata` command.

```
gcemetadata                                      # everything, as name: value
gcemetadata --query project --project-id
gcemetadata --query instance --netid 0 --external-ip
gcemetadata --query instance --identity https://example.com
gcemetadata --help                               # the options of this instance
```

The options come from the directory listings of the metadata server, one for
each entry, so `--help` shows what the instance has. `man gcemetadata` lists
the options that are always there.

What differs from the old tool, apart from the version it prints:

- Messages and the usage text that follows a mistake go to stderr. The old tool
  wrote the usage text and `The use of --query is required.` to stdout.
- Where the old tool stopped with a Python error (a name that the category does
  not have, a subnet that does not exist, a file that cannot be opened, a disk
  with a number of ten or more, `-a` as the last argument), this one prints a
  message and goes on.
- It works with the same API versions through `cm.api_versions()`. `--version`
  works without a metadata server. Each request waits up to five seconds (the
  old tool waited twenty).
- The audience of the identity token is percent-encoded.

The rest is kept on purpose, including its oddities: a name used in more than
one place (`id`, `type`) is looked up in a fixed order, XML values are not
escaped, and with no options the dump has the token of the default service
account and an identity token for the audience `None`. The tests run the old
tool against the same fake server when its checkout is next to this one, or in
the directory in `GCEMETADATA_OLD`.

## Python API

```python
import cloud_metadata as cm

cm.detect_provider()                  # "amazon", "microsoft", ...
cm.get("private-ipv4")                  # str
cm.get("region", provider="google", timeout=5)
cm.query("compute.tags")              # JMESPath against the primary document
cm.raw()                              # the primary document, unevaluated
cm.keys()                             # standard keys the provider supports
cm.get("project-id", provider="google", api_version="beta")
cm.api_versions()                     # versions the service lists
cm.fetch("/computeMetadata/v1/instance/disks/")  # one path of the service, uncached
cm.identity("token", params={"audience": "https://example.com"})  # a JWT on Google
cm.identities()                       # identity names the provider offers
cm.providers()                        # registered provider names
cm.clear_cache()                      # forget cached documents and the detected provider
```

Errors derive from `cloud_metadata.CloudMetadataError`:

- `ProviderNotDetected`
- `KeyNotAvailable`
- `MetadataUnavailable`
- `DocumentNotFound`, also a `KeyError`: `query` or `raw` got an unknown document
- `InvalidExpression`, also a `ValueError`: `query` got an invalid expression
- `InvalidApiVersion`, also a `ValueError`: an `api_version` that is not valid,
  or one for a provider with no API versions
- `InvalidPath`, also a `ValueError`: `fetch` got a path that is not valid
- `InvalidIdentityRequest`, also a `ValueError`: `identity` got an unknown name
  or an unknown, missing or invalid parameter

`cloud_metadata.formatting` has `render(pairs, fmt, prefix=False)` and
`render_list(values, fmt, name="item")`, the code behind `--format`. Tools that
wrap cloud-metadata can use it to print their own names and values, for example
`render(pairs, "text", prefix=True)` for `name: value` lines.

## Standard keys

`instance-id`, `instance-type`, `region`, `zone`, `private-ipv4`,
`private-ipv6`, `public-ipv4`, `public-ipv6`, `ipv6`, `hostname`, `image-id`

IPv4 and IPv6 addresses are separate keys, so you always know which address
family you get. On an IPv6-only instance the IPv4 keys are unavailable, and
the other way round.

`ipv6` returns the first IPv6 address without saying whether it is public or
private. It works on every cloud. Use `private-ipv6` or `public-ipv6` when the
scope matters.

A provider may not support every key. A key whose value is empty on the
instance is also unavailable. Both cases raise `KeyNotAvailable` and exit
with code 3.

### Known gaps

- **Oracle:** IMDS does not expose public IP addresses, so `public-ipv4` and
  `public-ipv6` are unavailable. No external service is called to work around
  this.
- **AWS:** EC2 has no private IPv6 address, so `private-ipv6` is unavailable.
- **Alibaba:** the metadata does not say whether an IPv6 address is public or
  private, so `private-ipv6` and `public-ipv6` are unavailable. Use `ipv6`.
- **Google:** internal and external IPv6 addresses share one field, so they
  are told apart by range (`fd..` is private, `2...` is public).
- **Google:** `project-id` and `numeric-project-id` come from the project
  metadata, which is a second document. They are mapped on Google only, so they
  are not standard keys. `cloud-metadata keys` lists them after the standard
  keys. The instance document stays the primary one, so `query` and `raw` use it
  unless you pass `--document project`.
- **Google:** the metadata service is tried at `metadata.google.internal`, then
  `169.254.169.254`, then `fd20:ce::254` (the address of IPv6-only instances).
- **AWS:** `architecture` (`x86_64`, `arm64` and so on, as EC2 spells it) is
  mapped on AWS only, so it is not a standard key. The other clouds have no
  such field in their metadata. `cloud-metadata keys` lists it after the
  standard keys on AWS.
- **Azure:** `image-id` is the resource ID for images that are addressed by
  one (custom and gallery images). For Marketplace images it is the URN
  `publisher:offer:sku:version`, with the real version from `exactVersion`
  (or `version`, which may be `latest`, if that is empty). It is unavailable
  if the image has neither. `latest` can name different images over time.
- **Azure and Google:** `zone` is empty on instances that are not in a zone.
- **Alibaba:** `public-ipv4` is the public address of the primary network
  interface. An attached Elastic IP (`eipv4`) is not mapped.
- **AWS in containers:** with IMDSv2 and a hop limit of 1, the token request
  from inside a container times out. The error message then names the hop
  limit. Raise `HttpPutResponseHopLimit` to 2 or allow IMDSv1.

## Detection

1. If `CLOUD_METADATA_PROVIDER` is set, that provider is used.
2. The DMI files (`sys_vendor`, `product_name`, `chassis_asset_tag`) are
   compared with each provider. A match is confirmed with the provider's
   metadata service. If that fails, DMI is trusted and a warning is logged.
3. If DMI is inconclusive, every provider's metadata service is probed in
   registry order.
4. As a last step, `dmidecode -s system-manufacturer` is tried.
5. If nothing matches, `ProviderNotDetected` is raised.

`DMI_DIR_PATH` overrides the DMI directory (default `/sys/class/dmi/id`), for
testing. The result is cached for the life of the process. Each failed
metadata probe can wait for the timeout, so use `--provider` or
`CLOUD_METADATA_PROVIDER` where the cloud is known.

The detection code is ported from
[cloud-registration-engine](https://github.com/SUSE-Enceladus/cloud-registration-engine).

## Status

- **Verified on real instances:** the metadata mappings for Amazon, Azure and
  Google.
- **Not yet verified on real instances:** the Oracle and Alibaba mappings come
  from each cloud's documentation. The test fixtures are also derived from
  documentation, not captured from instances.
- **Go container image:** it has not been built or run yet, because the
  machine it was written on has no container runtime.
- **RPM specs:** `python-cloud-metadata.spec` and `cloud-metadata.spec` are
  being built on OBS in
  [Cloud:Tools:CI](https://build.opensuse.org/package/show/Cloud:Tools:CI/python-cloud-metadata)
  ([Go version](https://build.opensuse.org/package/show/Cloud:Tools:CI/cloud-metadata)).
  Check the build results there and run `rpmlint` on the packages before
  relying on them.
- **Releases:** version 1.1.0 is the first tagged release. The Python package
  is on [PyPI](https://pypi.org/project/cloud-metadata/), and the Go binaries
  are on [GitHub Releases](https://github.com/smarlowucf/cloud-metadata/releases).

Reports from Oracle and Alibaba instances are especially welcome.

## Contributing

### Adding a provider

In the code base, a cloud is one JSON file in
`src/cloud_metadata/providers/data/` and one line in `index.json` there. The
file layout is described in `providers/_loader.py`. The Go version embeds a
copy of the same files, which `go/scripts/sync-data.sh` updates. At runtime,
register a `ProviderSpec` from Python:

```python
import cloud_metadata as cm

cm.register(
    cm.ProviderSpec(
        name="examplecloud",
        dmi_match=("examplecloud",),
        probes=(cm.Probe("/v1/"),),
        base_urls=("http://169.254.169.254",),
        documents={"instance": cm.Document("/v1/instance", "json")},
        keys={"instance-id": ("instance", "id")},
    )
)
cm.get("instance-id", provider="examplecloud")
```

`register()` validates the spec and raises `ValueError` for a duplicate name
unless `replace=True` is given. The command line only knows the built-in
providers. `DESIGN.md` describes the spec in detail.

### Development

```
poetry install
make check      # ruff, ruff format --check, pytest with coverage, poetry build
make fmt        # fix lint findings and format
make go-check   # gofmt, go vet and go test for the Go version in go/
make check-all  # both
```

The test suite uses no network access. See `DESIGN.md` for the design and
`PLAN.md` for the implementation plan.

### Releasing

1. Run `poetry run bump-my-version bump patch` (or `minor` or `major`). It
   updates the version in `pyproject.toml`, `src/cloud_metadata/__init__.py`
   and both spec files. It does not commit or tag, and it does not write the
   `.changes` entries, so add those by hand.
2. Commit the bump and the `.changes` entries and push them to `main`.
3. Push a signed tag `vX.Y.Z` for that commit, and the tag `go/vX.Y.Z` for the
   same commit so that `go install` can find the Go module.

The `vX.Y.Z` tag starts two workflows. `publish.yml` runs `make check`, builds
the package and publishes it on PyPI. `release.yml` runs `make go-check` and
publishes the Go binaries and `checksums.txt` on a GitHub release. Both fail
if the tag does not match `__version__` and the version in `pyproject.toml`.
The `go/vX.Y.Z` tag starts nothing.

PyPI uses trusted publishing, so there is no API token. The project's
"Publishing" settings on PyPI name the owner `smarlowucf`, the repository
`cloud-metadata`, the workflow `publish.yml` and the environment `pypi`.

### Packaging

`python-cloud-metadata.spec` is a SUSE multibuild Python spec. It builds the
package for each Python flavour that is 3.11 or later and installs
`/usr/bin/cloud-metadata` through `update-alternatives`.
`python-cloud-metadata.changes` is the changelog for OBS. It also installs
`/usr/bin/gcemetadata` and its man page, and obsoletes `python-gcemetadata`.
The details are in `DESIGN.md` section 12.

The Go version has its own spec, `cloud-metadata.spec`. Make its sources with
`go/scripts/make-rpm-sources.sh`. The two packages install the same
`/usr/bin/cloud-metadata`, so they conflict, and a system has one or the
other.

## License

GPL-3.0-or-later. See `LICENSE`.
