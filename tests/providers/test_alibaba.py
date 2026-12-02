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
from cloud_metadata.errors import KeyNotAvailable
from cloud_metadata.providers._spec import STANDARD_KEYS

SPEC = registry.get_spec("alibaba")

BASE = "http://100.100.100.200"
META = f"{BASE}/latest/meta-data"
TOKEN = "ali-fake-token"  # noqa: S105

# key -> (path under /latest/meta-data, fixture file, expected value)
CASES = {
    "instance-id": ("instance-id", "instance-id.txt", "i-bp1example0123456"),
    "instance-type": ("instance/instance-type", "instance-type.txt", "ecs.g6e.large"),
    "region": ("region-id", "region-id.txt", "cn-hangzhou"),
    "zone": ("zone-id", "zone-id.txt", "cn-hangzhou-i"),
    "private-ipv4": ("private-ipv4", "private-ipv4.txt", "192.168.0.10"),
    "public-ipv4": ("public-ipv4", "public-ipv4.txt", "203.0.113.40"),
    "hostname": ("hostname", "hostname.txt", "iZbp1example0123456"),
    "ipv6": (
        "network/interfaces/macs/00:16:3e:0f:aa:bb/ipv6s",
        "ipv6s.txt",
        "2408:4000:325:a204:1875:217f:184a:e4e",
    ),
    "image-id": (
        "image-id",
        "image-id.txt",
        "aliyun_3_x64_20G_alibase_20210425.vhd",
    ),
}


@pytest.fixture
def ecs(imds):
    """An instance that requires the token on every metadata request."""
    imds.add("PUT", f"{BASE}/latest/api/token", TOKEN)
    imds.add_fixture(
        "GET",
        f"{META}/mac",
        "alibaba",
        "mac.txt",
        require_header="X-aliyun-ecs-metadata-token",
    )
    for path, fixture, _ in CASES.values():
        imds.add_fixture(
            "GET",
            f"{META}/{path}",
            "alibaba",
            fixture,
            require_header="X-aliyun-ecs-metadata-token",
        )
    imds.add(
        "GET", f"{META}/", "instance-id", require_header="X-aliyun-ecs-metadata-token"
    )
    return imds


@pytest.mark.parametrize("key", CASES)
def test_every_standard_key_resolves(ecs, key):
    assert engine.resolve(SPEC, key) == CASES[key][2]


def test_scope_specific_ipv6_keys_and_architecture_are_unmapped():
    assert set(SPEC.keys) == set(CASES)
    assert set(STANDARD_KEYS) - set(SPEC.keys) == {
        "private-ipv6",
        "public-ipv6",
        "architecture",
    }


def test_token_flow(ecs):
    for key in CASES:
        engine.resolve(SPEC, key)
    assert ecs.count("PUT") == 1
    assert ecs.headers_of(0)["x-aliyun-ecs-metadata-token-ttl-seconds"] == "21600"
    assert ecs.headers_of(1)["x-aliyun-ecs-metadata-token"] == TOKEN


def test_plain_requests_when_token_mode_is_unavailable(imds):
    imds.add("PUT", f"{BASE}/latest/api/token", status=404)
    imds.add_fixture("GET", f"{META}/region-id", "alibaba", "region-id.txt")
    assert engine.resolve(SPEC, "region") == "cn-hangzhou"
    assert "x-aliyun-ecs-metadata-token" not in imds.headers_of(1)


def test_missing_public_ip_is_not_available(ecs):
    ecs.routes[("GET", f"{META}/public-ipv4")] = [(404, "")]
    with pytest.raises(KeyNotAvailable, match="public-ipv4"):
        engine.resolve(SPEC, "public-ipv4")


def test_empty_public_ip_is_not_available(ecs):
    ecs.routes[("GET", f"{META}/public-ipv4")] = [(200, "\n")]
    with pytest.raises(KeyNotAvailable, match="public-ipv4"):
        engine.resolve(SPEC, "public-ipv4")


def test_each_key_is_its_own_request(ecs):
    engine.resolve(SPEC, "region")
    engine.resolve(SPEC, "zone")
    gets = [r.full_url for r in ecs.calls if r.get_method() == "GET"]
    assert gets == [f"{META}/region-id", f"{META}/zone-id"]


def test_detected_through_probe(ecs):
    assert detect.check_imds(SPEC) is True


@pytest.mark.parametrize(
    ("value", "expected"),
    [("Alibaba Cloud", "alibaba"), ("Alibaba Cloud ECS", "alibaba"), ("QEMU", None)],
)
def test_dmi_values(value, expected):
    assert detect.match_dmi_text(value, (SPEC,)) == expected


@pytest.mark.parametrize("key", ["private-ipv6", "public-ipv6"])
def test_ipv6_keys_are_not_available(ecs, key):
    with pytest.raises(KeyNotAvailable, match=f"'{key}' is not available"):
        engine.resolve(SPEC, key)
    assert ecs.count() == 0


def test_ipv6_uses_the_mac_address_in_the_path(ecs):
    assert engine.resolve(SPEC, "ipv6") == "2408:4000:325:a204:1875:217f:184a:e4e"
    gets = [r.full_url for r in ecs.calls if r.get_method() == "GET"]
    assert gets == [
        f"{META}/mac",
        f"{META}/network/interfaces/macs/00:16:3e:0f:aa:bb/ipv6s",
    ]


@pytest.mark.parametrize(
    "body",
    ['["2408::1", "2408::2"]', "2408::1", "[2408::1]\n"],
)
def test_ipv6s_formats_are_read_tolerantly(ecs, body):
    path = f"{META}/network/interfaces/macs/00:16:3e:0f:aa:bb/ipv6s"
    ecs.routes[("GET", path)] = [(200, body)]
    assert engine.resolve(SPEC, "ipv6") == "2408::1"


def test_instance_without_ipv6_has_no_ipv6(ecs):
    path = f"{META}/network/interfaces/macs/00:16:3e:0f:aa:bb/ipv6s"
    ecs.routes[("GET", path)] = [(404, "")]
    with pytest.raises(KeyNotAvailable, match="ipv6"):
        engine.resolve(SPEC, "ipv6")


def test_ipv6_is_not_available_without_the_mac(imds):
    imds.add("PUT", f"{BASE}/latest/api/token", status=404)
    imds.add("GET", f"{META}/mac", status=404)
    with pytest.raises(KeyNotAvailable, match="ipv6"):
        engine.resolve(SPEC, "ipv6")
