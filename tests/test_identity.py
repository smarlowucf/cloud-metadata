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

"""Identity requests: spec validation, loading, the engine, the API and the CLI."""

import pytest

import cloud_metadata as cm
from cloud_metadata import cli, engine, registry
from cloud_metadata.errors import (
    InvalidIdentityRequest,
    KeyNotAvailable,
    MetadataUnavailable,
)
from cloud_metadata.providers._loader import spec_from_dict
from cloud_metadata.providers._spec import (
    Auth,
    Identity,
    IdentityParam,
    ProviderSpec,
)

BASE = "http://fake.test"
GOOGLE_PATH = "/computeMetadata/v1/instance/service-accounts/default/identity"


def make_spec(**identities):
    return ProviderSpec(
        name="fakecloud",
        base_urls=(BASE,),
        request_headers={"X-Flavor": "fake"},
        identities=identities,
    )


def google(imds, query, body="the.jwt.token"):
    imds.add("GET", f"http://metadata.google.internal{GOOGLE_PATH}?{query}", body)


# --- ProviderSpec validation ------------------------------------------------


@pytest.mark.parametrize(
    ("identity", "message"),
    [
        (Identity("no-slash"), "must start with '/'"),
        (Identity("/x/{mac}"), "placeholders are not supported"),
        (
            Identity("/x", (IdentityParam("a"), IdentityParam("a"))),
            "duplicate parameter",
        ),
        (Identity("/x", (IdentityParam(" "),)), "names must be non-empty"),
        (
            Identity("/x", (IdentityParam("a", required=True, default="1"),)),
            "required parameter cannot have a default",
        ),
        (
            Identity("/x", (IdentityParam("a", default="z", choices=("x", "y")),)),
            "not one of the choices",
        ),
    ],
)
def test_invalid_identity_specs_are_rejected(identity, message):
    with pytest.raises(ValueError, match=message):
        make_spec(token=identity)


def test_blank_identity_name_is_rejected():
    with pytest.raises(ValueError, match="names must be non-empty"):
        make_spec(**{" ": Identity("/x")})


# --- loader -------------------------------------------------------------------


def test_loader_reads_identities():
    spec = spec_from_dict(
        {
            "name": "x",
            "identities": [
                {
                    "name": "token",
                    "path": "/t?v=1",
                    "params": [
                        {"name": "aud", "required": True},
                        {"name": "fmt", "default": "a", "choices": ["a", "b"]},
                    ],
                },
                {"name": "plain", "path": "/p"},
            ],
        },
        "x.json",
    )
    assert list(spec.identities) == ["token", "plain"]
    assert spec.identities["token"].params == (
        IdentityParam("aud", required=True),
        IdentityParam("fmt", default="a", choices=("a", "b")),
    )
    assert spec.identities["plain"] == Identity("/p")


@pytest.mark.parametrize(
    ("identities", "message"),
    [
        ("nope", r"identities: must be a list"),
        ([{"name": "a"}], r"missing field 'path'"),
        ([{"name": "a", "path": "/x", "extra": 1}], r"unknown field 'extra'"),
        (
            [{"name": "a", "path": "/x"}, {"name": "a", "path": "/y"}],
            r"duplicate identity 'a'",
        ),
        (
            [{"name": "a", "path": "/x", "params": [{"name": "p", "required": "y"}]}],
            r"required: must be a boolean",
        ),
        (
            [{"name": "a", "path": "/x", "params": [{"name": "p", "default": 1}]}],
            r"default: must be a string",
        ),
        (
            [{"name": "a", "path": "/x", "params": [{"name": "p", "choices": "ab"}]}],
            r"choices: must be a list",
        ),
        ([{"name": "a", "path": "/x", "params": [{}]}], r"missing field 'name'"),
    ],
)
def test_loader_rejects_bad_identities(identities, message):
    with pytest.raises(ValueError, match=message):
        spec_from_dict({"name": "x", "identities": identities}, "x.json")


# --- engine -------------------------------------------------------------------


def test_params_are_appended_in_declared_order(imds):
    spec = make_spec(
        t=Identity("/t", (IdentityParam("b", default="2"), IdentityParam("a")))
    )
    imds.add("GET", f"{BASE}/t?b=2&a=1", "ok\n")
    assert engine.fetch_identity(spec, "t", {"a": "1"}) == "ok"


def test_optional_param_without_value_is_left_out(imds):
    spec = make_spec(t=Identity("/t", (IdentityParam("nonce"),)))
    imds.add("GET", f"{BASE}/t", "ok")
    assert engine.fetch_identity(spec, "t") == "ok"


def test_params_follow_an_existing_query_string(imds):
    spec = make_spec(t=Identity("/t?api-version=1", (IdentityParam("nonce"),)))
    imds.add("GET", f"{BASE}/t?api-version=1&nonce=42", "ok")
    assert engine.fetch_identity(spec, "t", {"nonce": "42"}) == "ok"


def test_values_are_percent_encoded(imds):
    spec = make_spec(t=Identity("/t", (IdentityParam("aud", required=True),)))
    imds.add("GET", f"{BASE}/t?aud=https%3A%2F%2Fx.test%2Fa%20b%26c%3Dd%0A", "ok")
    value = "https://x.test/a b&c=d\n"
    assert engine.fetch_identity(spec, "t", {"aud": value}) == "ok"


def test_provider_headers_are_sent(imds):
    spec = make_spec(t=Identity("/t"))
    imds.add("GET", f"{BASE}/t", "ok")
    engine.fetch_identity(spec, "t")
    assert imds.headers_of(0) == {"x-flavor": "fake"}


def test_identity_is_never_cached(imds):
    spec = make_spec(t=Identity("/t"))
    imds.add("GET", f"{BASE}/t", "first")
    imds.add("GET", f"{BASE}/t", "second")
    assert engine.fetch_identity(spec, "t") == "first"
    assert engine.fetch_identity(spec, "t") == "second"
    assert imds.count("GET", f"{BASE}/t") == 2


def test_identity_uses_the_token_flow(imds):
    spec = ProviderSpec(
        name="fakecloud",
        base_urls=(BASE,),
        auth=Auth("PUT", "/token", "X-Token"),
        identities={"t": Identity("/t")},
    )
    imds.add("PUT", f"{BASE}/token", "tok")
    imds.add("GET", f"{BASE}/t", "ok")
    assert engine.fetch_identity(spec, "t") == "ok"
    assert imds.headers_of(1)["x-token"] == "tok"


def test_identity_falls_back_to_the_next_base_url(imds):
    spec = ProviderSpec(
        name="fakecloud",
        base_urls=(BASE, "http://other.test"),
        identities={"t": Identity("/t")},
    )
    imds.add("GET", "http://other.test/t", "ok")
    assert engine.fetch_identity(spec, "t") == "ok"


@pytest.mark.parametrize(
    ("name", "params", "message"),
    [
        ("nope", {}, r"unknown identity 'nope' \(available: t\)"),
        ("t", {}, "needs the parameter 'aud'"),
        ("t", {"aud": ""}, "must not be empty"),
        ("t", {"aud": "a", "x": "1"}, r"no parameter 'x' \(available: aud, fmt\)"),
        ("t", {"aud": "a", "fmt": "c"}, "must be one of a, b, got 'c'"),
    ],
)
def test_invalid_requests_fail_before_any_request(imds, name, params, message):
    spec = make_spec(
        t=Identity(
            "/t",
            (
                IdentityParam("aud", required=True),
                IdentityParam("fmt", default="a", choices=("a", "b")),
            ),
        )
    )
    with pytest.raises(InvalidIdentityRequest, match=message):
        engine.fetch_identity(spec, name, params)
    assert imds.calls == []


def test_unexpected_param_is_reported_without_a_list_when_none_exist(imds):
    with pytest.raises(InvalidIdentityRequest, match=r"no parameter 'x'$"):
        engine.fetch_identity(make_spec(t=Identity("/t")), "t", {"x": "1"})


def test_provider_without_identities_is_not_available(imds):
    with pytest.raises(KeyNotAvailable, match="does not offer an identity"):
        engine.fetch_identity(make_spec(), "t")


def test_http_404_is_not_available(imds):
    imds.add("GET", f"{BASE}/t", status=404)
    with pytest.raises(KeyNotAvailable, match="not available on this instance"):
        engine.fetch_identity(make_spec(t=Identity("/t")), "t")


def test_empty_answer_is_not_available(imds):
    imds.add("GET", f"{BASE}/t", " \n")
    with pytest.raises(KeyNotAvailable, match="returned nothing"):
        engine.fetch_identity(make_spec(t=Identity("/t")), "t")


@pytest.mark.parametrize("status", [403, 500])
def test_other_http_errors_stay_unavailable(imds, status):
    imds.add("GET", f"{BASE}/t", status=status)
    with pytest.raises(MetadataUnavailable) as info:
        engine.fetch_identity(make_spec(t=Identity("/t")), "t")
    assert info.value.status == status


def test_unreachable_service_is_unavailable(imds):
    with pytest.raises(MetadataUnavailable, match="no metadata service reachable"):
        engine.fetch_identity(make_spec(t=Identity("/t")), "t")


# --- built-in providers -------------------------------------------------------


def test_google_token_defaults_match_gcemetadata(imds):
    google(imds, "audience=https%3A%2F%2Fexample.com&format=standard&licenses=FALSE")
    params = {"audience": "https://example.com"}
    assert cm.identity(params=params, provider="google") == "the.jwt.token"
    assert imds.headers_of(0) == {"metadata-flavor": "Google"}


def test_google_token_full_format_with_licenses(imds):
    google(imds, "audience=a&format=full&licenses=TRUE")
    params = {"audience": "a", "format": "full", "licenses": "TRUE"}
    assert cm.identity("token", params=params, provider="google") == "the.jwt.token"


def test_google_token_needs_an_audience(imds):
    with pytest.raises(InvalidIdentityRequest, match="'audience'"):
        cm.identity(provider="google")


@pytest.mark.parametrize(("param", "value"), [("format", "tiny"), ("licenses", "true")])
def test_google_token_rejects_other_values(imds, param, value):
    with pytest.raises(InvalidIdentityRequest, match=param):
        cm.identity(params={"audience": "a", param: value}, provider="google")


@pytest.mark.parametrize("name", ["document", "pkcs7", "signature", "rsa2048"])
def test_amazon_identities_use_the_token_flow(imds, name):
    base = "http://169.254.169.254"
    imds.add("PUT", f"{base}/latest/api/token", "tok")
    imds.add("GET", f"{base}/latest/dynamic/instance-identity/{name}", f"{name}-data")
    assert cm.identity(name, provider="amazon") == f"{name}-data"
    assert imds.headers_of(1)["x-aws-ec2-metadata-token"] == "tok"


def test_amazon_default_identity_is_the_document(imds):
    base = "http://169.254.169.254"
    imds.add("PUT", f"{base}/latest/api/token", "tok")
    imds.add("GET", f"{base}/latest/dynamic/instance-identity/document", "{}")
    assert cm.identity(provider="amazon") == "{}"


def test_microsoft_attested_document_without_nonce(imds):
    url = "http://169.254.169.254/metadata/attested/document?api-version=2025-04-07"
    imds.add("GET", url, '{"encoding": "pkcs7", "signature": "MII"}')
    assert (
        cm.identity(provider="microsoft") == '{"encoding": "pkcs7", "signature": "MII"}'
    )
    assert imds.headers_of(0) == {"metadata": "true"}


def test_microsoft_attested_document_with_nonce(imds):
    url = (
        "http://169.254.169.254/metadata/attested/document"
        "?api-version=2025-04-07&nonce=1234567890"
    )
    imds.add("GET", url, "{}")
    assert (
        cm.identity("attested", params={"nonce": "1234567890"}, provider="microsoft")
        == "{}"
    )


@pytest.mark.parametrize("provider", ["oracle", "alibaba"])
def test_providers_without_identities(imds, provider):
    assert cm.identities(provider=provider) == ()
    with pytest.raises(KeyNotAvailable, match="does not offer an identity"):
        cm.identity(provider=provider)
    assert imds.calls == []


def test_identities_lists_names_in_order_without_a_request(imds):
    assert cm.identities(provider="amazon") == (
        "document",
        "pkcs7",
        "signature",
        "rsa2048",
    )
    assert imds.calls == []


def test_identity_detects_the_provider(imds, monkeypatch, tmp_path):
    (tmp_path / "sys_vendor").write_text("Google")
    monkeypatch.setenv("DMI_DIR_PATH", str(tmp_path))
    monkeypatch.delenv("CLOUD_METADATA_PROVIDER", raising=False)
    google(imds, "audience=a&format=standard&licenses=FALSE")
    imds.add("GET", "http://metadata.google.internal/computeMetadata/v1/", "ok")
    assert cm.identity(params={"audience": "a"}) == "the.jwt.token"


def test_all_builtin_identities_are_exported_types():
    assert isinstance(registry.get_spec("google").identities["token"], cm.Identity)
    assert cm.IdentityParam("x").required is False


# --- CLI ----------------------------------------------------------------------


def run(capsys, *argv):
    code = cli.main(list(argv))
    out, err = capsys.readouterr()
    return code, out, err


def test_cli_prints_the_token_alone(imds, capsys):
    google(imds, "audience=a&format=full&licenses=FALSE")
    code, out, err = run(
        capsys,
        "identity",
        "token",
        "--provider",
        "google",
        "--param",
        "audience=a",
        "--param",
        "format=full",
    )
    assert (code, out, err) == (0, "the.jwt.token\n", "")


def test_cli_names_the_identity(imds, capsys):
    base = "http://169.254.169.254"
    imds.add("PUT", f"{base}/latest/api/token", "tok")
    imds.add("GET", f"{base}/latest/dynamic/instance-identity/pkcs7", "MII")
    code, out, _ = run(capsys, "identity", "pkcs7", "--provider", "amazon")
    assert (code, out) == (0, "MII\n")


def test_cli_value_may_contain_equals_signs(imds, capsys):
    google(imds, "audience=a%3Db&format=standard&licenses=FALSE")
    code, out, _ = run(
        capsys, "identity", "token", "--provider", "google", "--param", "audience=a=b"
    )
    assert (code, out) == (0, "the.jwt.token\n")


def test_cli_requires_the_identity_name(capsys):
    with pytest.raises(SystemExit) as info:
        cli.main(["identity", "--provider", "google"])
    assert info.value.code == 2
    assert "name" in capsys.readouterr().err


@pytest.mark.parametrize("text", ["audience", "=x"])
def test_cli_param_without_key_or_equals_is_a_usage_error(capsys, text):
    with pytest.raises(SystemExit) as info:
        cli.main(["identity", "token", "--provider", "google", "--param", text])
    assert info.value.code == 2
    assert "KEY=VALUE" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("argv", "code", "message"),
    [
        (["token", "--provider", "google"], 2, "needs the parameter 'audience'"),
        (
            [
                "token",
                "--provider",
                "google",
                "--param",
                "audience=a",
                "--param",
                "audience=b",
            ],
            2,
            "more than once",
        ),
        (["nope", "--provider", "google"], 2, "unknown identity 'nope'"),
        (["token", "--provider", "oracle"], 3, "does not offer an identity"),
        (
            ["token", "--provider", "google", "--param", "audience=a"],
            4,
            "no metadata service",
        ),
    ],
)
def test_cli_exit_codes(imds, capsys, argv, code, message):
    actual, out, err = run(capsys, "identity", *argv)
    assert actual == code
    assert out == ""
    assert err.startswith("cloud-metadata: error: ")
    assert message in err
