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

import cloud_metadata as cm
from cloud_metadata import detect, engine, registry
from cloud_metadata.errors import KeyNotAvailable
from cloud_metadata.providers._spec import STANDARD_KEYS

SPEC = registry.get_spec("google")

DNS = "http://metadata.google.internal"
V4 = "http://169.254.169.254"
NATIVE_V6 = "http://[fd20:ce::254]"
V6 = "http://[::ffff:169.254.169.254]"
PATH = "/computeMetadata/v1/instance/?recursive=true"
PROJECT_PATH = "/computeMetadata/v1/project/?recursive=true"

EXPECTED = {
    "instance-id": "1234567890123456789",
    "instance-type": "e2-medium",
    "region": "us-central1",
    "zone": "us-central1-a",
    "private-ipv4": "10.128.0.5",
    "private-ipv6": "fd20:1a2b:3c4d::",
    "public-ipv4": "203.0.113.30",
    "public-ipv6": "2600:1900:4000:1a2b::",
    "ipv6": "fd20:1a2b:3c4d::",
    "hostname": "example-vm.us-central1-a.c.example-project.internal",
    "image-id": "projects/debian-cloud/global/images/debian-12-bookworm-v20260101",
}


PROJECT_KEYS = {
    "project-id": "example-project",
    "numeric-project-id": "123456789012",
}


def cm_keys():
    return cm.keys(provider="google")


@pytest.fixture
def gce(imds):
    imds.add_fixture("GET", DNS + PATH, "google", "instance.json")
    return imds


@pytest.mark.parametrize(("key", "value"), EXPECTED.items())
def test_every_standard_key_resolves(gce, key, value):
    assert engine.resolve(SPEC, key) == value


def test_all_standard_keys_are_mapped():
    assert set(SPEC.keys) == set(EXPECTED) | set(PROJECT_KEYS)
    assert set(STANDARD_KEYS) <= set(SPEC.keys)


def test_metadata_flavor_header_is_sent(gce):
    engine.resolve(SPEC, "zone")
    assert gce.headers_of(0) == {"metadata-flavor": "Google"}


def test_dns_name_is_tried_first(gce):
    engine.resolve(SPEC, "zone")
    assert gce.calls[0].full_url == DNS + PATH


def test_falls_back_to_ipv4_then_the_native_ipv6_address(imds):
    imds.add_fixture("GET", NATIVE_V6 + PATH, "google", "instance.json")
    assert engine.resolve(SPEC, "zone") == "us-central1-a"
    assert [r.full_url for r in imds.calls] == [
        DNS + PATH,
        V4 + PATH,
        NATIVE_V6 + PATH,
    ]


def test_falls_back_to_the_mapped_ipv6_address_last(imds):
    imds.add_fixture("GET", V6 + PATH, "google", "instance.json")
    assert engine.resolve(SPEC, "zone") == "us-central1-a"
    assert [r.full_url for r in imds.calls] == [
        DNS + PATH,
        V4 + PATH,
        NATIVE_V6 + PATH,
        V6 + PATH,
    ]


def test_base_urls_keep_the_dns_name_first():
    assert SPEC.base_urls == (DNS, V4, NATIVE_V6, V6)


def test_instance_is_the_primary_document():
    assert next(iter(SPEC.documents)) == "instance"


@pytest.mark.parametrize(("key", "value"), PROJECT_KEYS.items())
def test_project_keys_resolve_from_the_project_document(imds, key, value):
    imds.add_fixture("GET", DNS + PROJECT_PATH, "google", "project.json")
    assert engine.resolve(SPEC, key) == value
    assert [r.full_url for r in imds.calls] == [DNS + PROJECT_PATH]


def test_project_keys_do_not_fetch_the_instance_document(imds):
    imds.add_fixture("GET", DNS + PROJECT_PATH, "google", "project.json")
    engine.resolve(SPEC, "project-id")
    assert imds.count("GET", DNS + PATH) == 0


def test_project_id_is_not_available_without_a_project_id(imds):
    imds.add("GET", DNS + PROJECT_PATH, '{"projectId": ""}')
    with pytest.raises(KeyNotAvailable, match="project-id"):
        engine.resolve(SPEC, "project-id")


def test_project_keys_are_not_standard_keys():
    assert not set(PROJECT_KEYS) & set(STANDARD_KEYS)
    assert cm_keys()[-2:] == ("numeric-project-id", "project-id")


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


def test_instance_without_ipv6_has_no_ipv6_keys(imds):
    imds.add_fixture("GET", DNS + PATH, "google", "instance-private.json")
    for key in ("private-ipv6", "public-ipv6", "ipv6"):
        with pytest.raises(KeyNotAvailable, match=key):
            engine.resolve(SPEC, key)


@pytest.mark.parametrize(
    ("ipv6s", "private", "public"),
    [
        ('["fd20:1::/96"]', "fd20:1::", None),
        ('["2600:1900:4000::/96"]', None, "2600:1900:4000::"),
        ('"2600:1900:4000::5"', None, "2600:1900:4000::5"),
        ("[]", None, None),
    ],
)
def test_ipv6_is_classified_by_range(imds, ipv6s, private, public):
    body = '{"networkInterfaces": [{"ip": "10.0.0.1", "ipv6s": %s}]}' % ipv6s  # noqa: UP031
    imds.add("GET", DNS + PATH, body)
    for key, expected in (("private-ipv6", private), ("public-ipv6", public)):
        if expected is None:
            with pytest.raises(KeyNotAvailable, match=key):
                engine.resolve(SPEC, key)
        else:
            assert engine.resolve(SPEC, key) == expected
