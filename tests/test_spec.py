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

import pytest

from cloud_metadata.providers._spec import Auth, Document, Probe, ProviderSpec


def make_amazon_spec():
    return ProviderSpec(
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


def test_amazon_example_builds():
    spec = make_amazon_spec()
    assert spec.name == "amazon"
    assert spec.probes[0].path == "/latest/meta-data/"
    assert spec.auth.apply_header == "X-aws-ec2-metadata-token"
    assert spec.keys["public-ipv4"] == ("public-ipv4", None)


def test_first_document_is_primary():
    assert next(iter(make_amazon_spec().documents)) == "identity"


def test_defaults_are_empty():
    spec = ProviderSpec(name="x")
    assert spec.dmi_match == ()
    assert spec.probes == ()
    assert spec.auth is None
    assert not spec.documents
    assert not spec.keys


@pytest.mark.parametrize("name", ["", "   ", None, 5])
def test_name_must_be_non_empty_string(name):
    with pytest.raises(ValueError, match="name"):
        ProviderSpec(name=name)


def test_key_must_reference_defined_document():
    with pytest.raises(ValueError, match=r"keys\['region'\].*'missing'"):
        ProviderSpec(
            name="x",
            documents={"doc": Document("/d", "json")},
            keys={"region": ("missing", "region")},
        )


def test_key_with_defined_document_is_accepted():
    spec = ProviderSpec(
        name="x",
        documents={"doc": Document("/d", "json")},
        keys={"region": ("doc", "region")},
    )
    assert spec.keys["region"] == ("doc", "region")


def test_amazon_example_is_valid():
    make_amazon_spec()


@pytest.mark.parametrize(
    "url",
    ["https://169.254.169.254", "ftp://x", "169.254.169.254", "http://", ""],
)
def test_base_urls_must_be_http(url):
    with pytest.raises(ValueError, match=r"base_urls\[1\]"):
        ProviderSpec(name="x", base_urls=("http://169.254.169.254", url))


@pytest.mark.parametrize(
    "url",
    [
        "http://169.254.169.254",
        "http://[fd00:ec2::254]",
        "http://[::ffff:169.254.169.254]",
        "http://metadata.google.internal",
        "http://100.100.100.200",
    ],
)
def test_base_urls_accept_ipv4_ipv6_and_dns(url):
    assert ProviderSpec(name="x", base_urls=(url,)).base_urls == (url,)


def test_probe_path_must_start_with_slash():
    with pytest.raises(ValueError, match=r"probes\[0\].path"):
        ProviderSpec(name="x", probes=(Probe("latest/meta-data/"),))


def test_probe_must_not_be_a_full_url():
    with pytest.raises(ValueError, match=r"probes\[0\].path"):
        ProviderSpec(name="x", probes=(Probe("http://169.254.169.254/x"),))


def test_document_path_must_start_with_slash():
    with pytest.raises(ValueError, match=r"documents\['d'\].path"):
        ProviderSpec(name="x", documents={"d": Document("d", "json")})


def test_document_format_must_be_known():
    with pytest.raises(ValueError, match=r"documents\['d'\].format.*'xml'"):
        ProviderSpec(name="x", documents={"d": Document("/d", "xml")})


def test_text_document_with_expression_is_accepted():
    spec = ProviderSpec(
        name="x",
        documents={"d": Document("/d", "text")},
        keys={"k": ("d", "first_ipv6(@)")},
    )
    assert spec.keys["k"] == ("d", "first_ipv6(@)")


def test_expression_must_be_a_string():
    with pytest.raises(ValueError, match=r"keys\['k'\].*string"):
        ProviderSpec(
            name="x",
            documents={"d": Document("/d", "json")},
            keys={"k": ("d", 5)},
        )


def test_text_document_without_expression_is_accepted():
    ProviderSpec(
        name="x", documents={"d": Document("/d", "text")}, keys={"k": ("d", None)}
    )


@pytest.mark.parametrize("expression", ["foo.bar", None])
def test_json_document_with_or_without_expression_is_accepted(expression):
    ProviderSpec(
        name="x",
        documents={"d": Document("/d", "json")},
        keys={"k": ("d", expression)},
    )


def test_auth_method_must_be_known():
    auth = Auth(method="DELETE", path="/t", apply_header="X-Token")
    with pytest.raises(ValueError, match=r"auth.method.*'DELETE'"):
        ProviderSpec(name="x", auth=auth)


def test_auth_path_must_start_with_slash():
    auth = Auth(method="PUT", path="t", apply_header="X-Token")
    with pytest.raises(ValueError, match=r"auth.path"):
        ProviderSpec(name="x", auth=auth)


@pytest.mark.parametrize("header", ["", "  "])
def test_auth_apply_header_must_be_set(header):
    auth = Auth(method="PUT", path="/t", apply_header=header)
    with pytest.raises(ValueError, match=r"auth.apply_header"):
        ProviderSpec(name="x", auth=auth)


MAC_PATH = "/net/{mac}/ipv6s"


def test_document_params_are_accepted():
    spec = ProviderSpec(
        name="x",
        documents={
            "mac": Document("/mac", "text"),
            "ipv6s": Document(MAC_PATH, "text", params={"mac": "mac"}),
        },
    )
    assert spec.documents["ipv6s"].params == {"mac": "mac"}


def test_document_params_default_to_empty():
    assert not Document("/d", "json").params


def test_placeholder_without_param_is_rejected():
    with pytest.raises(ValueError, match=r"documents\['d'\].params.*'mac'"):
        ProviderSpec(name="x", documents={"d": Document(MAC_PATH, "text")})


def test_param_without_placeholder_is_rejected():
    with pytest.raises(ValueError, match=r"documents\['d'\].params"):
        ProviderSpec(
            name="x",
            documents={
                "mac": Document("/mac", "text"),
                "d": Document("/d", "text", params={"mac": "mac"}),
            },
        )


def test_param_must_reference_a_defined_document():
    with pytest.raises(ValueError, match=r"params\['mac'\]: unknown document 'nope'"):
        ProviderSpec(
            name="x",
            documents={"d": Document(MAC_PATH, "text", params={"mac": "nope"})},
        )


def test_param_must_reference_a_text_document():
    with pytest.raises(ValueError, match=r"params\['mac'\].*must be a text"):
        ProviderSpec(
            name="x",
            documents={
                "mac": Document("/mac", "json"),
                "d": Document(MAC_PATH, "text", params={"mac": "mac"}),
            },
        )


def test_param_cannot_reference_itself():
    with pytest.raises(ValueError, match="depends on itself"):
        ProviderSpec(
            name="x",
            documents={"d": Document(MAC_PATH, "text", params={"mac": "d"})},
        )


def test_param_cycles_are_rejected():
    with pytest.raises(ValueError, match="depends on itself"):
        ProviderSpec(
            name="x",
            documents={
                "a": Document("/a/{b}", "text", params={"b": "b"}),
                "b": Document("/b/{a}", "text", params={"a": "a"}),
            },
        )


def test_chained_params_are_accepted():
    ProviderSpec(
        name="x",
        documents={
            "a": Document("/a", "text"),
            "b": Document("/b/{a}", "text", params={"a": "a"}),
            "c": Document("/c/{b}", "text", params={"b": "b"}),
        },
    )
