# cloud-metadata: one metadata command for every public cloud

## Description

Every public cloud exposes instance metadata (instance ID, region, IP
addresses and so on) through its own metadata service, and each one has a
different URL layout, authentication scheme and response format. Tools that
run on more than one cloud end up carrying separate code for each of them.

`cloud-metadata` is a small Python package and command line tool that
hides those differences. It detects which cloud it is running on and returns
the same standard values with the same command everywhere:

```
$ cloud-metadata provider
amazon
$ cloud-metadata get private-ipv4
10.0.1.25
$ cloud-metadata get region
eu-central-1
```

The same call works on Azure, Google Cloud, Oracle Cloud Infrastructure and
Alibaba Cloud. Python packages can use the same functionality directly:

```python
import cloud_metadata as cm

cm.detect_provider()
cm.get("instance-id")
```

## Goals for this Hackweek

- A single CLI and Python API with identical commands for standard metadata
  values on every supported cloud.
- Automatic cloud detection, building on the detection code in
  `registration-engine`.
- A simple per-cloud table of JMESPath expressions that maps each standard
  key (for example `private-ipv4`) to the right field in that cloud's metadata.
- Initial support for AWS, Azure, Google Cloud, Oracle Cloud Infrastructure
  and Alibaba Cloud.
- A `register()` function so a new cloud can be plugged in at runtime
  without changing the package. Adding a cloud to the codebase is one JSON
  data file and one line in the provider index.
- Keep it lightweight: `jmespath` is the only runtime dependency, and HTTP
  uses the standard library.
- Ruff-clean code, `pyproject.toml` with a Poetry build, and an RPM spec for
  SUSE Python flavours.

## Notes on approach

The original idea was a compiled Go tool to keep images and containers as
small as possible. This implementation uses Python instead, because several
existing Python packages need to call the API directly. The cost is that a
Python interpreter is required, which matters for minimal container images.
A Go implementation of the CLI, which reads the same provider tables, is in
`go/` (see `DESIGN.md`, section 16).

Plugin Oriented Programming (POP) is not used. Providers are plain data
definitions, which keeps the package simple.

## Resources

- Detection code: `src/registration_engine/provider.py` in
  [cloud-registration-engine](https://github.com/SUSE-Enceladus/cloud-registration-engine)
- [JMESPath](https://jmespath.org/)
- Design document: `DESIGN.md`
