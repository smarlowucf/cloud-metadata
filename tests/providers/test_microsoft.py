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

import json
from pathlib import Path

import pytest

from cloud_metadata import detect, engine, registry
from cloud_metadata.errors import KeyNotAvailable, MetadataUnavailable
from cloud_metadata.providers._spec import STANDARD_KEYS

FIXTURES = Path(__file__).parents[1] / "fixtures" / "microsoft"

SPEC = registry.get_spec("microsoft")

V4 = "http://169.254.169.254"
V6 = "http://[::ffff:169.254.169.254]"
PATH = "/metadata/instance?api-version=2025-04-07"
PROBE_PATH = "/metadata/instance?api-version=2021-02-01"

EXPECTED = {
    "instance-id": "02aab8a4-74ef-476e-8182-f6d2ba4166a6",
    "instance-type": "Standard_D2s_v5",
    "region": "westeurope",
    "zone": "1",
    "private-ipv4": "10.144.133.132",
    "private-ipv6": "fd00:db8:1::4",
    "public-ipv4": "203.0.113.20",
    "public-ipv6": "2001:db8:10::4",
    "ipv6": "fd00:db8:1::4",
    "hostname": "examplevmname",
    "image-id": "canonical:0001-com-ubuntu-server-jammy:22_04-lts-gen2:22.04.202401010",
}


@pytest.fixture
def azure(imds):
    imds.add_fixture("GET", V4 + PATH, "microsoft", "instance.json")
    return imds


@pytest.mark.parametrize(("key", "value"), EXPECTED.items())
def test_standard_keys_resolve(azure, key, value):
    assert engine.resolve(SPEC, key) == value


def test_all_standard_keys_are_mapped():
    assert set(SPEC.keys) == set(EXPECTED)
    assert set(SPEC.keys) == set(STANDARD_KEYS)


def test_metadata_header_is_sent(azure):
    engine.resolve(SPEC, "region")
    assert azure.headers_of(0) == {"metadata": "true"}


def test_document_is_fetched_once_for_all_keys(azure):
    for key in EXPECTED:
        engine.resolve(SPEC, key)
    assert azure.count() == 1


def test_marketplace_image_id_is_the_urn_with_the_exact_version(azure):
    assert engine.resolve(SPEC, "image-id") == EXPECTED["image-id"]


def test_marketplace_image_id_falls_back_to_the_version(imds):
    instance = json.loads((FIXTURES / "instance.json").read_text(encoding="utf-8"))
    instance["compute"]["storageProfile"]["imageReference"]["exactVersion"] = ""
    imds.add("GET", V4 + PATH, json.dumps(instance))
    assert engine.resolve(SPEC, "image-id") == (
        "canonical:0001-com-ubuntu-server-jammy:22_04-lts-gen2:latest"
    )


def test_image_without_id_or_complete_reference_has_no_image_id(imds):
    instance = json.loads((FIXTURES / "instance.json").read_text(encoding="utf-8"))
    instance["compute"]["storageProfile"]["imageReference"]["sku"] = ""
    imds.add("GET", V4 + PATH, json.dumps(instance))
    with pytest.raises(KeyNotAvailable, match="image-id"):
        engine.resolve(SPEC, "image-id")


def test_custom_image_id_resolves(imds):
    imds.add_fixture("GET", V4 + PATH, "microsoft", "instance-custom-image.json")
    assert engine.resolve(SPEC, "image-id").endswith("/images/my-image")


@pytest.mark.parametrize(
    "key", ["zone", "public-ipv4", "private-ipv6", "public-ipv6", "ipv6"]
)
def test_empty_values_are_not_available(imds, key):
    imds.add_fixture("GET", V4 + PATH, "microsoft", "instance-custom-image.json")
    with pytest.raises(KeyNotAvailable):
        engine.resolve(SPEC, key)


def test_ipv4_mapped_ipv6_endpoint_is_used_as_fallback(imds):
    imds.add_fixture("GET", V6 + PATH, "microsoft", "instance.json")
    assert engine.resolve(SPEC, "instance-id") == EXPECTED["instance-id"]


def test_missing_header_response_is_metadata_unavailable(imds):
    imds.add("GET", V4 + PATH, status=400)
    with pytest.raises(MetadataUnavailable, match="HTTP 400"):
        engine.resolve(SPEC, "region")


def test_detected_through_probe(imds):
    # The probe stays on the old API version. It only confirms the service.
    imds.add_fixture("GET", V4 + PROBE_PATH, "microsoft", "instance.json")
    assert detect.check_imds(SPEC) is True


@pytest.mark.parametrize("value", ["Microsoft Corporation", "Virtual Machine", "azure"])
def test_dmi_values(value):
    expected = None if value == "Virtual Machine" else "microsoft"
    assert detect.match_dmi_text(value, (SPEC,)) == expected
