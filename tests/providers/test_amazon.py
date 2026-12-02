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

from cloud_metadata import detect, engine, registry
from cloud_metadata.errors import KeyNotAvailable, MetadataUnavailable
from cloud_metadata.providers._spec import STANDARD_KEYS

SPEC = registry.get_spec("amazon")

V4 = "http://169.254.169.254"
V6 = "http://[fd00:ec2::254]"
TOKEN = "AQAAAFAKETOKEN=="  # noqa: S105

EXPECTED = {
    "instance-id": "i-0123456789abcdef0",
    "instance-type": "t3.micro",
    "region": "eu-central-1",
    "zone": "eu-central-1a",
    "private-ipv4": "10.0.1.25",
    "public-ipv4": "203.0.113.10",
    "public-ipv6": "2001:db8:1234:1a00::25",
    "ipv6": "2001:db8:1234:1a00::25",
    "hostname": "ip-10-0-1-25.eu-central-1.compute.internal",
    "image-id": "ami-0123456789abcdef0",
    "architecture": "x86_64",
}


@pytest.fixture
def aws(imds):
    """An IMDSv2-only instance: every GET needs the token."""
    needs_token = {"require_header": "X-aws-ec2-metadata-token"}
    imds.add("PUT", f"{V4}/latest/api/token", TOKEN)
    imds.add_fixture(
        "GET",
        f"{V4}/latest/dynamic/instance-identity/document",
        "amazon",
        "identity.json",
        **needs_token,
    )
    for path, fixture in (("local-ipv4", "local-ipv4.txt"), ("ipv6", "ipv6.txt")):
        imds.add_fixture(
            "GET", f"{V4}/latest/meta-data/{path}", "amazon", fixture, **needs_token
        )
    imds.add_fixture(
        "GET",
        f"{V4}/latest/meta-data/public-ipv4",
        "amazon",
        "public-ipv4.txt",
        **needs_token,
    )
    imds.add_fixture(
        "GET",
        f"{V4}/latest/meta-data/hostname",
        "amazon",
        "hostname.txt",
        **needs_token,
    )
    imds.add("GET", f"{V4}/latest/meta-data/", "instance-id", **needs_token)
    return imds


@pytest.mark.parametrize(("key", "value"), EXPECTED.items())
def test_every_standard_key_resolves(aws, key, value):
    assert engine.resolve(SPEC, key) == value


def test_all_standard_keys_but_private_ipv6_are_mapped():
    assert set(SPEC.keys) == set(EXPECTED)
    assert set(STANDARD_KEYS) - set(SPEC.keys) == {"private-ipv6"}


def test_token_is_requested_once_for_all_keys(aws):
    for key in EXPECTED:
        engine.resolve(SPEC, key)
    assert aws.count("PUT") == 1
    gets = [i for i, r in enumerate(aws.calls) if r.get_method() == "GET"]
    assert all(aws.headers_of(i)["x-aws-ec2-metadata-token"] == TOKEN for i in gets)


def test_token_request_asks_for_a_ttl(aws):
    engine.resolve(SPEC, "region")
    assert aws.headers_of(0)["x-aws-ec2-metadata-token-ttl-seconds"] == "60"


def test_imdsv1_fallback_when_token_request_is_refused(imds):
    imds.add("PUT", f"{V4}/latest/api/token", status=403)
    imds.add_fixture(
        "GET",
        f"{V4}/latest/dynamic/instance-identity/document",
        "amazon",
        "identity.json",
    )
    assert engine.resolve(SPEC, "instance-id") == EXPECTED["instance-id"]
    assert "x-aws-ec2-metadata-token" not in imds.headers_of(1)


def test_ipv6_endpoint_is_used_when_ipv4_is_unreachable(imds):
    imds.add("PUT", f"{V6}/latest/api/token", TOKEN)
    imds.add_fixture(
        "GET",
        f"{V6}/latest/dynamic/instance-identity/document",
        "amazon",
        "identity.json",
    )
    assert engine.resolve(SPEC, "region") == "eu-central-1"


def test_no_public_ip_is_key_not_available(aws):
    aws.routes[("GET", f"{V4}/latest/meta-data/public-ipv4")] = [(404, "")]
    with pytest.raises(KeyNotAvailable, match="public-ipv4"):
        engine.resolve(SPEC, "public-ipv4")


def test_service_failure_is_metadata_unavailable(imds):
    with pytest.raises(MetadataUnavailable):
        engine.resolve(SPEC, "instance-id")


def test_detected_through_imdsv2_probe(aws):
    assert detect.check_imds(SPEC) is True


@pytest.mark.parametrize(
    "vendor", ["Amazon EC2", "amazon", "xen ec2", "Amazon EC2 m5.large"]
)
def test_dmi_values_match(vendor):
    assert detect.match_dmi_text(vendor, (SPEC,)) == "amazon"


def test_hypervisor_vendor_alone_does_not_match():
    assert detect.match_dmi_text("QEMU", (SPEC,)) is None


def test_private_ipv6_is_not_available_and_makes_no_request(aws):
    with pytest.raises(KeyNotAvailable, match="'private-ipv6' is not available"):
        engine.resolve(SPEC, "private-ipv6")
    assert aws.count() == 0


def test_ipv6_only_instance_has_no_private_ipv4(aws):
    aws.routes[("GET", f"{V4}/latest/meta-data/local-ipv4")] = [(404, "")]
    with pytest.raises(KeyNotAvailable, match="private-ipv4"):
        engine.resolve(SPEC, "private-ipv4")
    assert engine.resolve(SPEC, "public-ipv6") == "2001:db8:1234:1a00::25"


def test_instance_without_ipv6_has_no_public_ipv6(aws):
    aws.routes[("GET", f"{V4}/latest/meta-data/ipv6")] = [(404, "")]
    for key in ("public-ipv6", "ipv6"):
        with pytest.raises(KeyNotAvailable, match=key):
            engine.resolve(SPEC, key)


def test_private_ipv4_ignores_the_identity_document_private_ip(aws):
    # privateIp in the identity document holds the IPv6 address on IPv6-only
    # instances, so it must not be used for the IPv4 key.
    assert "privateIp" not in str(SPEC.keys)
