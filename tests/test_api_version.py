# Copyright (c) 2026 SUSE LLC. All rights reserved.
#
# This file is part of cloud-metadata. cloud-metadata provides one command
# and one Python API that return the same standard instance metadata on every
# supported public cloud.
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program.  If not, see <http://www.gnu.org/licenses/>.

"""API versions: spec validation, loading, the engine, the API and the CLI."""

import pytest

import cloud_metadata as cm
from cloud_metadata import cli, engine, registry
from cloud_metadata.errors import (
    InvalidApiVersion,
    KeyNotAvailable,
    MetadataUnavailable,
)
from cloud_metadata.providers._loader import spec_from_dict
from cloud_metadata.providers._spec import (
    ApiVersion,
    Document,
    Identity,
    ProviderSpec,
    VersionList,
    is_valid_api_version,
)

BASE = "http://fake.test"
GOOGLE = "http://metadata.google.internal"
V4 = "http://169.254.169.254"


def make_spec(**kwargs):
    kwargs.setdefault(
        "api_version", ApiVersion("v1", VersionList("/versions", "lines"))
    )
    return ProviderSpec(name="fakecloud", base_urls=(BASE,), **kwargs)


# --- validation and loading ---------------------------------------------------


@pytest.mark.parametrize("value", ["v1", "latest", "2025-04-07", "1.0", "a_b"])
def test_valid_versions(value):
    assert is_valid_api_version(value)


@pytest.mark.parametrize(
    "value",
    ["", "a/b", "a?b", "a&b", "a#b", "a%41", "a b", "a\n", "\u00e9", "../x", None],
)
def test_invalid_versions(value):
    assert not is_valid_api_version(value)


@pytest.mark.parametrize(
    ("kwargs", "message"),
    [
        (
            {
                "documents": {"d": Document("/{api_version}/d", "text")},
                "api_version": None,
            },
            r"documents\['d'\].path: uses \{api_version\} but the provider has no",
        ),
        (
            {"identities": {"i": Identity("/{api_version}/i")}, "api_version": None},
            r"identities\['i'\].path: uses \{api_version\}",
        ),
        (
            {"api_version": ApiVersion("a/b", VersionList("/v"))},
            "api_version.default: not a valid version",
        ),
        (
            {"api_version": ApiVersion("v1", VersionList("v"))},
            "api_version.versions.path: must start with '/'",
        ),
        (
            {"api_version": ApiVersion("v1", VersionList("/v", "xml"))},
            "api_version.versions.format: must be one of",
        ),
        (
            {"api_version": ApiVersion("v1", VersionList("/v", "json"))},
            "api_version.versions.field: needed for json and only for json",
        ),
        (
            {"api_version": ApiVersion("v1", VersionList("/v", "lines", "x"))},
            "api_version.versions.field: needed for json and only for json",
        ),
    ],
)
def test_invalid_api_version_specs(kwargs, message):
    with pytest.raises(ValueError, match=message):
        make_spec(**kwargs)


def test_the_placeholder_is_allowed_in_documents_and_identities():
    spec = make_spec(
        documents={"d": Document("/{api_version}/d?x={api_version}", "text")},
        identities={"i": Identity("/{api_version}/i")},
    )
    assert spec.api_version is not None


def test_the_placeholder_cannot_be_a_param():
    with pytest.raises(ValueError, match="do not match params"):
        make_spec(
            documents={
                "v": Document("/v", "text"),
                "d": Document("/{api_version}", "text", {"api_version": "v"}),
            }
        )


def test_loader_reads_api_version():
    spec = spec_from_dict(
        {
            "name": "x",
            "api_version": {
                "default": "2",
                "versions": {"path": "/v", "format": "json", "field": "all"},
            },
            "documents": [{"name": "d", "path": "/{api_version}/d", "format": "text"}],
        },
        "x.json",
    )
    assert spec.api_version == ApiVersion("2", VersionList("/v", "json", "all"))


def test_loader_format_defaults_to_lines():
    spec = spec_from_dict(
        {"name": "x", "api_version": {"default": "1", "versions": {"path": "/v"}}},
        "x.json",
    )
    assert spec.api_version == ApiVersion("1", VersionList("/v", "lines", None))


@pytest.mark.parametrize(
    ("api_version", "message"),
    [
        ("nope", "api_version: must be an object"),
        ({"default": "1"}, "missing field 'versions'"),
        ({"versions": {"path": "/"}}, "missing field 'default'"),
        ({"default": 1, "versions": {"path": "/"}}, "default: must be a string"),
        ({"default": "1", "versions": {}}, "missing field 'path'"),
        ({"default": "1", "versions": {"path": "/", "x": 1}}, "unknown field 'x'"),
        (
            {"default": "1", "versions": {"path": "/", "field": 1}},
            "field: must be a string",
        ),
        (
            {"default": "1", "versions": {"path": "/", "format": 1}},
            "format: must be a string",
        ),
        (
            {"default": "1", "extra": 1, "versions": {"path": "/"}},
            "unknown field 'extra'",
        ),
    ],
)
def test_loader_rejects_bad_api_versions(api_version, message):
    with pytest.raises(ValueError, match=message):
        spec_from_dict({"name": "x", "api_version": api_version}, "x.json")


# --- engine -------------------------------------------------------------------


def test_default_version_goes_into_the_path(imds):
    spec = make_spec(documents={"d": Document("/{api_version}/d", "text")})
    imds.add("GET", f"{BASE}/v1/d", "one")
    assert engine.get_document(spec, "d") == "one"


def test_given_version_goes_into_the_path_and_the_query(imds):
    spec = make_spec(
        documents={"d": Document("/x/d?api-version={api_version}", "text")}
    )
    imds.add("GET", f"{BASE}/x/d?api-version=2020-01-01", "old")
    assert engine.get_document(spec, "d", api_version="2020-01-01") == "old"


def test_each_version_has_its_own_cache_entry(imds):
    spec = make_spec(documents={"d": Document("/{api_version}/d", "text")})
    imds.add("GET", f"{BASE}/v1/d", "one")
    imds.add("GET", f"{BASE}/v2/d", "two")
    assert engine.get_document(spec, "d") == "one"
    assert engine.get_document(spec, "d", api_version="v2") == "two"
    assert engine.get_document(spec, "d", api_version="v1") == "one"
    assert engine.get_document(spec, "d", api_version="v2") == "two"
    assert imds.count("GET") == 2


def test_the_version_reaches_documents_that_fill_params(imds):
    spec = make_spec(
        documents={
            "mac": Document("/{api_version}/mac", "text"),
            "nic": Document("/{api_version}/nic/{mac}", "json", {"mac": "mac"}),
        },
        keys={"ip": ("nic", "ip")},
    )
    imds.add("GET", f"{BASE}/v2/mac", "aa:bb")
    imds.add("GET", f"{BASE}/v2/nic/aa:bb", '{"ip": "1.2.3.4"}')
    assert engine.resolve(spec, "ip", api_version="v2") == "1.2.3.4"


def test_evaluate_and_resolve_pass_the_version(imds):
    spec = make_spec(
        documents={"d": Document("/{api_version}/d", "json")},
        keys={"k": ("d", "a")},
    )
    imds.add("GET", f"{BASE}/v2/d", '{"a": "x"}')
    assert engine.evaluate(spec, "a", api_version="v2") == "x"
    assert engine.resolve(spec, "k", api_version="v2") == "x"


def test_identity_path_uses_the_version(imds):
    spec = make_spec(identities={"i": Identity("/{api_version}/i")})
    imds.add("GET", f"{BASE}/v1/i", "default")
    imds.add("GET", f"{BASE}/v9/i", "nine")
    assert engine.fetch_identity(spec, "i") == "default"
    assert engine.fetch_identity(spec, "i", api_version="v9") == "nine"


@pytest.mark.parametrize(
    "value", ["", "a/b", "a?b", "a&b=c", "a#b", "a b", "../x", "\u00e9"]
)
def test_unsafe_versions_fail_before_any_request(imds, value):
    spec = make_spec(documents={"d": Document("/{api_version}/d", "text")})
    with pytest.raises(InvalidApiVersion, match="invalid API version"):
        engine.get_document(spec, "d", api_version=value)
    assert imds.calls == []


def test_a_version_for_a_provider_without_versions_is_rejected(imds):
    spec = make_spec(api_version=None, documents={"d": Document("/d", "text")})
    with pytest.raises(InvalidApiVersion, match="the provider has no API versions"):
        engine.get_document(spec, "d", api_version="v1")
    assert imds.calls == []


def test_no_version_for_a_provider_without_versions_is_fine(imds):
    spec = make_spec(api_version=None, documents={"d": Document("/d", "text")})
    imds.add("GET", f"{BASE}/d", "x")
    assert engine.get_document(spec, "d") == "x"


def test_lines_listing_drops_slashes_and_blank_lines(imds):
    imds.add("GET", f"{BASE}/versions", "v1/\n\n beta/ \nv2\n")
    assert engine.api_versions(make_spec()) == ("v1", "beta", "v2")


def test_json_listing(imds):
    spec = make_spec(api_version=ApiVersion("1", VersionList("/v", "json", "all")))
    imds.add("GET", f"{BASE}/v", '{"all": ["2017-03-01", "2025-04-07"]}')
    assert engine.api_versions(spec) == ("2017-03-01", "2025-04-07")


@pytest.mark.parametrize("body", ["[]", '{"x": []}', '{"all": "no"}', '{"all": [1]}'])
def test_json_listing_without_a_list_is_unavailable(imds, body):
    spec = make_spec(api_version=ApiVersion("1", VersionList("/v", "json", "all")))
    imds.add("GET", f"{BASE}/v", body)
    with pytest.raises(MetadataUnavailable, match="has no 'all' list"):
        engine.api_versions(spec)


def test_json_listing_with_invalid_json_is_unavailable(imds):
    spec = make_spec(api_version=ApiVersion("1", VersionList("/v", "json", "all")))
    imds.add("GET", f"{BASE}/v", "<html>")
    with pytest.raises(MetadataUnavailable, match="not valid JSON"):
        engine.api_versions(spec)


def test_listing_404_is_not_available(imds):
    imds.add("GET", f"{BASE}/versions", status=404)
    with pytest.raises(KeyNotAvailable, match="lists no API versions"):
        engine.api_versions(make_spec())


def test_listing_failures_stay_unavailable(imds):
    imds.add("GET", f"{BASE}/versions", status=500)
    with pytest.raises(MetadataUnavailable) as info:
        engine.api_versions(make_spec())
    assert info.value.status == 500


def test_provider_without_versions_has_no_listing(imds):
    with pytest.raises(KeyNotAvailable, match="the provider has no API versions"):
        engine.api_versions(make_spec(api_version=None))


# --- built-in providers -------------------------------------------------------


def test_google_default_is_v1_and_other_versions_work(imds):
    imds.add(
        "GET",
        f"{GOOGLE}/computeMetadata/v1/project/?recursive=true",
        '{"projectId": "a"}',
    )
    imds.add(
        "GET",
        f"{GOOGLE}/computeMetadata/beta/project/?recursive=true",
        '{"projectId": "b"}',
    )
    assert cm.get("project-id", provider="google") == "a"
    assert cm.get("project-id", provider="google", api_version="beta") == "b"


def test_google_token_uses_the_version(imds):
    query = "audience=a&format=standard&licenses=FALSE"
    path = "/computeMetadata/beta/instance/service-accounts/default/identity"
    imds.add("GET", f"{GOOGLE}{path}?{query}", "jwt")
    assert (
        cm.identity(
            "token", params={"audience": "a"}, provider="google", api_version="beta"
        )
        == "jwt"
    )


def test_google_versions(imds):
    imds.add("GET", f"{GOOGLE}/computeMetadata", "v1/\nbeta/\n")
    assert cm.api_versions(provider="google") == ("v1", "beta")


def test_amazon_default_is_latest_and_the_token_path_is_fixed(imds):
    imds.add("PUT", f"{V4}/latest/api/token", "tok")
    imds.add("GET", f"{V4}/2021-07-15/meta-data/hostname", "h\n")
    assert cm.get("hostname", provider="amazon", api_version="2021-07-15") == "h"
    assert imds.calls[0].full_url == f"{V4}/latest/api/token"


def test_amazon_versions(imds):
    imds.add("PUT", f"{V4}/latest/api/token", "tok")
    imds.add("GET", f"{V4}/", "1.0\n2021-07-15\nlatest\n")
    assert cm.api_versions(provider="amazon") == ("1.0", "2021-07-15", "latest")


def test_microsoft_version_goes_into_the_query(imds):
    imds.add(
        "GET",
        f"{V4}/metadata/instance?api-version=2021-02-01",
        '{"compute": {"vmId": "x"}}',
    )
    assert (
        cm.query("compute.vmId", provider="microsoft", api_version="2021-02-01") == "x"
    )


def test_microsoft_attested_uses_the_version_and_the_nonce(imds):
    imds.add(
        "GET", f"{V4}/metadata/attested/document?api-version=2020-09-01&nonce=1", "{}"
    )
    got = cm.identity(
        "attested",
        params={"nonce": "1"},
        provider="microsoft",
        api_version="2020-09-01",
    )
    assert got == "{}"


def test_microsoft_versions(imds):
    imds.add(
        "GET",
        f"{V4}/metadata/versions",
        '{"apiVersions": ["2017-03-01", "2025-04-07"]}',
    )
    assert cm.api_versions(provider="microsoft") == ("2017-03-01", "2025-04-07")


@pytest.mark.parametrize("provider", ["oracle", "alibaba"])
def test_providers_without_versions(imds, provider):
    with pytest.raises(InvalidApiVersion):
        cm.get("instance-id", provider=provider, api_version="v1")
    with pytest.raises(KeyNotAvailable, match="no API versions"):
        cm.api_versions(provider=provider)
    assert imds.calls == []


def test_builtin_versioned_paths_match_the_old_fixed_paths():
    # The default must keep what the paths were before they had a placeholder.
    google = registry.get_spec("google")
    assert google.api_version.default == "v1"
    amazon = registry.get_spec("amazon")
    assert amazon.api_version.default == "latest"
    assert registry.get_spec("microsoft").api_version.default == "2025-04-07"
    assert amazon.auth.path == "/latest/api/token"


# --- CLI ----------------------------------------------------------------------


def run(capsys, *argv):
    code = cli.main(list(argv))
    out, err = capsys.readouterr()
    return code, out, err


def test_cli_get_with_an_api_version(imds, capsys):
    imds.add(
        "GET",
        f"{GOOGLE}/computeMetadata/beta/project/?recursive=true",
        '{"projectId": "b"}',
    )
    code, out, _ = run(
        capsys, "get", "project-id", "--provider", "google", "--api-version", "beta"
    )
    assert (code, out) == (0, "b\n")


def test_cli_query_raw_and_identity_take_an_api_version(imds, capsys):
    imds.add("GET", f"{V4}/metadata/instance?api-version=2021-02-01", '{"a": 1}')
    imds.add("GET", f"{V4}/metadata/attested/document?api-version=2021-02-01", "{}")
    args = ["--provider", "microsoft", "--api-version", "2021-02-01"]
    assert run(capsys, "query", "a", *args)[:2] == (0, "1\n")
    assert run(capsys, "raw", *args)[:2] == (0, '{\n  "a": 1\n}\n')
    assert run(capsys, "identity", "attested", *args)[:2] == (0, "{}\n")


def test_cli_versions(imds, capsys):
    imds.add("GET", f"{GOOGLE}/computeMetadata", "v1/\nbeta/\n")
    code, out, _ = run(capsys, "versions", "--provider", "google")
    assert (code, out) == (0, "v1\nbeta\n")


def test_cli_fetch_and_keys_have_no_api_version_option(capsys):
    for argv in (
        ["fetch", "/a", "--api-version", "v1"],
        ["keys", "--api-version", "v1"],
    ):
        with pytest.raises(SystemExit) as info:
            cli.main(argv)
        assert info.value.code == 2
    capsys.readouterr()


@pytest.mark.parametrize(
    ("argv", "code", "message"),
    [
        (
            ["get", "instance-id", "--provider", "oracle", "--api-version", "v1"],
            2,
            "no API versions",
        ),
        (
            ["get", "instance-id", "--provider", "google", "--api-version", "a/b"],
            2,
            "invalid API version",
        ),
        (
            ["get", "instance-id", "--provider", "google", "--api-version", ""],
            2,
            "invalid API version",
        ),
        (["versions", "--provider", "oracle"], 3, "no API versions"),
        (["versions", "--provider", "google"], 4, "no metadata service"),
    ],
)
def test_cli_exit_codes(imds, capsys, argv, code, message):
    actual, out, err = run(capsys, *argv)
    assert actual == code
    assert out == ""
    assert err.startswith("cloud-metadata: error: ")
    assert message in err
