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

from cloud_metadata import detect, engine
from cloud_metadata.errors import KeyNotAvailable
from cloud_metadata.providers._spec import STANDARD_KEYS
from cloud_metadata.providers.google import SPEC

DNS = "http://metadata.google.internal"
V4 = "http://169.254.169.254"
V6 = "http://[::ffff:169.254.169.254]"
PATH = "/computeMetadata/v1/instance/?recursive=true"

EXPECTED = {
    "instance-id": "1234567890123456789",
    "instance-type": "e2-medium",
    "region": "us-central1",
    "zone": "us-central1-a",
    "private-ipv4": "10.128.0.5",
    "public-ipv4": "203.0.113.30",
    "hostname": "example-vm.us-central1-a.c.example-project.internal",
    "image-id": "projects/debian-cloud/global/images/debian-12-bookworm-v20260101",
}


@pytest.fixture
def gce(imds):
    imds.add_fixture("GET", DNS + PATH, "google", "instance.json")
    return imds


@pytest.mark.parametrize(("key", "value"), EXPECTED.items())
def test_every_standard_key_resolves(gce, key, value):
    assert engine.resolve(SPEC, key) == value


def test_ipv6_keys_are_unmapped():
    assert set(SPEC.keys) == set(EXPECTED)
    assert set(STANDARD_KEYS) - set(SPEC.keys) == {"private-ipv6", "public-ipv6"}


def test_metadata_flavor_header_is_sent(gce):
    engine.resolve(SPEC, "zone")
    assert gce.headers_of(0) == {"metadata-flavor": "Google"}


def test_dns_name_is_tried_first(gce):
    engine.resolve(SPEC, "zone")
    assert gce.calls[0].full_url == DNS + PATH


def test_falls_back_to_ipv4_then_mapped_ipv6(imds):
    imds.add_fixture("GET", V6 + PATH, "google", "instance.json")
    assert engine.resolve(SPEC, "zone") == "us-central1-a"
    assert [r.full_url for r in imds.calls] == [DNS + PATH, V4 + PATH, V6 + PATH]


def test_instance_without_external_ip_has_no_public_ip(imds):
    imds.add_fixture("GET", DNS + PATH, "google", "instance-private.json")
    with pytest.raises(KeyNotAvailable, match="public-ipv4"):
        engine.resolve(SPEC, "public-ipv4")
    assert engine.resolve(SPEC, "private-ipv4") == "10.128.0.5"


def test_empty_image_is_not_available(imds):
    imds.add_fixture("GET", DNS + PATH, "google", "instance-private.json")
    with pytest.raises(KeyNotAvailable, match="image-id"):
        engine.resolve(SPEC, "image-id")


def test_detected_through_probe(imds):
    imds.add("GET", f"{DNS}/computeMetadata/v1/", "instance/\nproject/\n")
    assert detect.check_imds(SPEC) is True


def test_dmi_values():
    assert detect.match_dmi_text("Google Compute Engine", (SPEC,)) == "google"
    assert detect.match_dmi_text("Google", (SPEC,)) == "google"


@pytest.mark.parametrize("key", ["private-ipv6", "public-ipv6"])
def test_ipv6_keys_are_not_available(gce, key):
    with pytest.raises(KeyNotAvailable, match=f"'{key}' is not available"):
        engine.resolve(SPEC, key)
    assert gce.count() == 0
