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

"""Every built-in provider resolves every standard key, or says why not."""

from pathlib import Path

import pytest

from cloud_metadata import engine, registry
from cloud_metadata._http import join_url
from cloud_metadata.errors import KeyNotAvailable
from cloud_metadata.providers._spec import STANDARD_KEYS

FIXTURE_DIR = Path(__file__).parents[1] / "fixtures"

# provider -> document name -> fixture file in tests/fixtures/<provider>/
FIXTURES = {
    "amazon": {
        "identity": "identity.json",
        "local-ipv4": "local-ipv4.txt",
        "public-ipv4": "public-ipv4.txt",
        "ipv6": "ipv6.txt",
        "hostname": "hostname.txt",
    },
    "microsoft": {"instance": "instance.json"},
    "google": {"instance": "instance.json", "project": "project.json"},
    "oracle": {"instance": "instance.json", "vnics": "vnics.json"},
    "alibaba": {
        "instance-id": "instance-id.txt",
        "instance-type": "instance-type.txt",
        "region-id": "region-id.txt",
        "zone-id": "zone-id.txt",
        "private-ipv4": "private-ipv4.txt",
        "public-ipv4": "public-ipv4.txt",
        "hostname": "hostname.txt",
        "image-id": "image-id.txt",
        "mac": "mac.txt",
        "ipv6s": "ipv6s.txt",
    },
}

# Keys that only one provider maps, and so are not standard keys.
PROVIDER_SPECIFIC_KEYS = {
    # only the EC2 identity document has an architecture
    "amazon": {"architecture"},
    # only Google has a project that the instance belongs to
    "google": {"project-id", "numeric-project-id"},
}

# Standard keys that a provider cannot return for its fixture, and why.
UNAVAILABLE = {
    # EC2 has no private IPv6 address
    "amazon": {"private-ipv6"},
    # IMDS exposes no public addresses
    "oracle": {"public-ipv4", "public-ipv6"},
    # nothing in the metadata says if an IPv6 address is public or private
    "alibaba": {"private-ipv6", "public-ipv6"},
}


def test_builtin_providers_are_registered_in_a_fixed_order():
    assert registry.names() == (
        "amazon",
        "microsoft",
        "google",
        "oracle",
        "alibaba",
    )


def test_every_builtin_has_fixtures_and_a_dmi_match_and_a_probe():
    for spec in registry.specs():
        assert spec.name in FIXTURES
        assert spec.dmi_match, spec.name
        assert spec.probes, spec.name
        assert spec.base_urls, spec.name


def test_standard_keys():
    assert STANDARD_KEYS == (
        "instance-id",
        "instance-type",
        "region",
        "zone",
        "private-ipv4",
        "private-ipv6",
        "public-ipv4",
        "public-ipv6",
        "ipv6",
        "hostname",
        "image-id",
    )


@pytest.mark.parametrize("name", FIXTURES)
def test_providers_only_map_standard_keys_and_declared_extras(name):
    extras = PROVIDER_SPECIFIC_KEYS.get(name, set())
    assert set(registry.get_spec(name).keys) <= set(STANDARD_KEYS) | extras


@pytest.mark.parametrize("name", FIXTURES)
def test_unmapped_keys_are_exactly_the_declared_gaps(name):
    spec = registry.get_spec(name)
    unmapped = set(STANDARD_KEYS) - set(spec.keys)
    assert unmapped <= UNAVAILABLE.get(name, set())


@pytest.mark.parametrize("name", FIXTURES)
def test_every_document_has_a_fixture(name):
    spec = registry.get_spec(name)
    assert set(spec.documents) == set(FIXTURES[name])


def _resolved_path(spec, name, document):
    """The document path with its placeholders filled from the fixtures."""
    doc = spec.documents[document]
    values = {}
    for param, target in doc.params.items():
        fixture = FIXTURES[name][target]
        values[param] = (FIXTURE_DIR / name / fixture).read_text().strip()
    if spec.api_version:
        values["api_version"] = spec.api_version.default
    return doc.path.format(**values)


@pytest.mark.parametrize("key", STANDARD_KEYS)
@pytest.mark.parametrize("name", FIXTURES)
def test_key_resolves_or_is_a_declared_gap(imds, name, key):
    spec = registry.get_spec(name)
    base = spec.base_urls[0]
    if spec.auth:
        imds.add(spec.auth.method, join_url(base, spec.auth.path), "fake-token")
    for document, filename in FIXTURES[name].items():
        url = join_url(base, _resolved_path(spec, name, document))
        imds.add_fixture("GET", url, name, filename)
    if key in UNAVAILABLE.get(name, set()):
        with pytest.raises(KeyNotAvailable):
            engine.resolve(spec, key)
    else:
        value = engine.resolve(spec, key)
        assert isinstance(value, str)
        assert value
        assert value == value.strip()
