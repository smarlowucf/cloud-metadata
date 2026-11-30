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
from cloud_metadata.errors import KeyNotAvailable, MetadataUnavailable
from cloud_metadata.providers.oracle import SPEC

BASE = "http://169.254.169.254"

EXPECTED = {
    "instance-id": "ocid1.instance.oc1.phx.anyhqljexample",
    "instance-type": "VM.Standard.E4.Flex",
    "region": "us-phoenix-1",
    "zone": "Uocm:PHX-AD-1",
    "private-ip": "10.0.0.2",
    "hostname": "example-instance",
    "image-id": "ocid1.image.oc1.phx.aaaaaaaaexample",
}


@pytest.fixture
def oci(imds):
    imds.add_fixture("GET", f"{BASE}/opc/v2/instance/", "oracle", "instance.json")
    imds.add_fixture("GET", f"{BASE}/opc/v2/vnics/", "oracle", "vnics.json")
    return imds


@pytest.mark.parametrize(("key", "value"), EXPECTED.items())
def test_standard_keys_resolve(oci, key, value):
    assert engine.resolve(SPEC, key) == value


def test_all_other_standard_keys_are_mapped():
    assert set(SPEC.keys) == set(EXPECTED)


def test_public_ip_is_not_available_and_makes_no_request(oci):
    with pytest.raises(KeyNotAvailable, match="'public-ip' is not available"):
        engine.resolve(SPEC, "public-ip")
    assert oci.count() == 0


def test_authorization_header_and_v2_paths(oci):
    engine.resolve(SPEC, "instance-id")
    engine.resolve(SPEC, "private-ip")
    assert [r.full_url for r in oci.calls] == [
        f"{BASE}/opc/v2/instance/",
        f"{BASE}/opc/v2/vnics/",
    ]
    for index in range(2):
        assert oci.headers_of(index) == {"authorization": "Bearer Oracle"}


def test_instance_and_vnics_are_separate_cached_documents(oci):
    for key in EXPECTED:
        engine.resolve(SPEC, key)
    assert oci.count() == 2


def test_primary_document_is_the_instance():
    assert engine.primary_document(SPEC) == "instance"


def test_instance_keys_do_not_need_the_vnic_endpoint(imds):
    imds.add_fixture("GET", f"{BASE}/opc/v2/instance/", "oracle", "instance.json")
    assert engine.resolve(SPEC, "region") == "us-phoenix-1"


def test_missing_vnic_document_means_key_not_available(imds):
    imds.add("GET", f"{BASE}/opc/v2/vnics/", status=404)
    with pytest.raises(KeyNotAvailable):
        engine.resolve(SPEC, "private-ip")


def test_unreachable_is_metadata_unavailable(imds):
    with pytest.raises(MetadataUnavailable):
        engine.resolve(SPEC, "instance-id")


def test_empty_vnic_list_has_no_private_ip(imds):
    imds.add("GET", f"{BASE}/opc/v2/vnics/", "[]")
    with pytest.raises(KeyNotAvailable, match="private-ip"):
        engine.resolve(SPEC, "private-ip")


def test_detected_through_probe(oci):
    assert detect.check_imds(SPEC) is True


def test_imdsv1_only_path_is_not_used(imds):
    imds.add("GET", f"{BASE}/opc/v1/instance/", "{}")
    assert detect.check_imds(SPEC) is False


@pytest.mark.parametrize(
    ("value", "expected"),
    [("OracleCloud.com", "oracle"), ("Oracle Corporation", None), ("QEMU", None)],
)
def test_dmi_values(value, expected):
    assert detect.match_dmi_text(value, (SPEC,)) == expected
