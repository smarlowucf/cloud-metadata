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

"""A provider registered at runtime works with no change to the engine.

These tests use the real registry with the five built-in providers.
"""

import pytest

import cloud_metadata as cm
from cloud_metadata import registry
from cloud_metadata.providers._spec import Auth, Document, Probe, ProviderSpec

BASE = "http://metadata.fake.test"
BUILTINS = ("amazon", "microsoft", "google", "oracle", "alibaba")


def fake_spec(**overrides):
    fields = {
        "name": "fakecloud",
        "dmi_match": ("fakecloud",),
        "probes": (Probe("/v1/"),),
        "base_urls": (BASE,),
        "request_headers": {"X-Fake": "yes"},
        "auth": Auth(
            method="POST",
            path="/v1/token",
            request_headers={"X-Ttl": "30"},
            apply_header="X-Fake-Token",
        ),
        "documents": {
            "instance": Document("/v1/instance", "json"),
            "hostname": Document("/v1/hostname", "text"),
        },
        "keys": {
            "instance-id": ("instance", "id"),
            "region": ("instance", "location.region"),
            "private-ipv4": ("instance", "nics[0].ip"),
            "hostname": ("hostname", None),
            "rack": ("instance", "rack"),
        },
    }
    fields.update(overrides)
    return ProviderSpec(**fields)


@pytest.fixture
def dmi(tmp_path, monkeypatch):
    monkeypatch.setenv("DMI_DIR_PATH", str(tmp_path))
    monkeypatch.delenv("CLOUD_METADATA_PROVIDER", raising=False)

    def write(vendor):
        (tmp_path / "sys_vendor").write_text(vendor)

    write("QEMU")
    return write


@pytest.fixture
def registered():
    """Restore the built-in registry after the test."""
    before = dict(registry._registry)
    yield
    registry._registry.clear()
    registry._registry.update(before)
    registry._notify()


@pytest.fixture
def fake_cloud(imds, registered):
    imds.add("POST", f"{BASE}/v1/token", "tok-1")
    imds.add("GET", f"{BASE}/v1/", "ok", require_header="X-Fake-Token")
    imds.add(
        "GET",
        f"{BASE}/v1/instance",
        '{"id": "fake-1", "location": {"region": "mars-1"},'
        ' "nics": [{"ip": "10.9.8.7"}], "rack": ""}',
        require_header="X-Fake-Token",
    )
    imds.add("GET", f"{BASE}/v1/hostname", "fake-host\n", require_header="X-Fake-Token")
    return imds


def test_builtins_are_registered_first():
    assert cm.providers() == BUILTINS


def test_runtime_provider_is_last_in_registry_order(fake_cloud):
    cm.register(fake_spec())
    assert cm.providers() == (*BUILTINS, "fakecloud")


def test_detected_through_dmi_and_queried(fake_cloud, dmi):
    cm.register(fake_spec())
    dmi("FakeCloud Inc")
    assert cm.detect_provider() == "fakecloud"
    assert cm.get("instance-id") == "fake-1"
    assert cm.get("region") == "mars-1"
    assert cm.get("private-ipv4") == "10.9.8.7"
    assert cm.get("hostname") == "fake-host"


def test_detected_through_probe_when_dmi_is_inconclusive(fake_cloud, dmi):
    cm.register(fake_spec())
    assert cm.detect_provider() == "fakecloud"
    urls = [r.full_url for r in fake_cloud.calls]
    assert urls[-2:] == [f"{BASE}/v1/token", f"{BASE}/v1/"]


def test_custom_headers_and_token_flow_are_used(fake_cloud):
    cm.register(fake_spec())
    cm.get("instance-id", provider="fakecloud")
    token_request, document_request = fake_cloud.calls
    assert token_request.get_method() == "POST"
    assert fake_cloud.headers_of(0)["x-ttl"] == "30"
    assert fake_cloud.headers_of(0)["x-fake"] == "yes"
    assert fake_cloud.headers_of(1)["x-fake-token"] == "tok-1"
    assert document_request.get_method() == "GET"


def test_query_raw_and_keys_work(fake_cloud):
    cm.register(fake_spec())
    assert cm.query("location.region", provider="fakecloud") == "mars-1"
    assert cm.raw(provider="fakecloud")["id"] == "fake-1"
    assert cm.raw(provider="fakecloud", document="hostname") == "fake-host"
    assert cm.keys(provider="fakecloud") == (
        "instance-id",
        "region",
        "private-ipv4",
        "hostname",
        "rack",
    )


def test_non_standard_key_works(fake_cloud):
    cm.register(fake_spec(keys={"rack": ("instance", "id")}))
    assert cm.get("rack", provider="fakecloud") == "fake-1"


def test_empty_and_unmapped_keys_are_not_available(fake_cloud):
    cm.register(fake_spec())
    with pytest.raises(cm.KeyNotAvailable, match="no value"):
        cm.get("rack", provider="fakecloud")
    with pytest.raises(cm.KeyNotAvailable, match="not available"):
        cm.get("public-ipv4", provider="fakecloud")


def test_duplicate_name_is_rejected_without_replace(fake_cloud):
    cm.register(fake_spec())
    with pytest.raises(ValueError, match="already registered"):
        cm.register(fake_spec())
    assert cm.providers().count("fakecloud") == 1


def test_builtin_name_is_protected_too(registered):
    with pytest.raises(ValueError, match="'amazon' is already registered"):
        cm.register(fake_spec(name="amazon"))


def test_replace_swaps_the_spec_and_drops_cached_documents(fake_cloud):
    cm.register(fake_spec())
    assert cm.get("region", provider="fakecloud") == "mars-1"
    fake_cloud.routes[("GET", f"{BASE}/v1/instance")] = [
        (200, '{"id": "fake-2", "location": {"region": "venus-1"}}')
    ]
    # Same data and cached: no new request is made.
    assert cm.get("region", provider="fakecloud") == "mars-1"
    cm.register(fake_spec(), replace=True)
    assert cm.get("region", provider="fakecloud") == "venus-1"


def test_replace_can_change_a_mapping(fake_cloud):
    cm.register(fake_spec())
    cm.register(
        fake_spec(keys={"region": ("instance", "id")}),
        replace=True,
    )
    assert cm.get("region", provider="fakecloud") == "fake-1"
    assert cm.providers() == (*BUILTINS, "fakecloud")


def test_replacing_a_builtin_keeps_its_position(fake_cloud):
    cm.register(fake_spec(name="google"), replace=True)
    assert cm.providers() == BUILTINS
    assert cm.keys(provider="google")[0] == "instance-id"
    assert "rack" in cm.keys(provider="google")


def test_register_clears_the_detection_cache(fake_cloud, dmi):
    cm.register(fake_spec())
    dmi("FakeCloud Inc")
    assert cm.detect_provider() == "fakecloud"
    cm.register(fake_spec(name="second", dmi_match=("second",)))
    dmi("Second Inc")
    assert cm.detect_provider() == "second"


def test_unregister_removes_and_clears_the_detection_cache(fake_cloud, dmi):
    cm.register(fake_spec())
    dmi("FakeCloud Inc")
    assert cm.detect_provider() == "fakecloud"
    cm.unregister("fakecloud")
    assert cm.providers() == BUILTINS
    with pytest.raises(cm.ProviderNotDetected):
        cm.detect_provider()


def test_unregistered_provider_cannot_be_used(fake_cloud):
    cm.register(fake_spec())
    cm.unregister("fakecloud")
    with pytest.raises(cm.ProviderNotDetected, match="unknown provider"):
        cm.get("region", provider="fakecloud")
    with pytest.raises(cm.ProviderNotDetected, match="unknown provider"):
        cm.unregister("fakecloud")


def test_env_override_names_a_runtime_provider(fake_cloud, monkeypatch):
    cm.register(fake_spec())
    monkeypatch.setenv("CLOUD_METADATA_PROVIDER", "fakecloud")
    assert cm.detect_provider() == "fakecloud"
    assert cm.get("region") == "mars-1"


def test_invalid_spec_is_rejected_by_validation(registered):
    with pytest.raises(ValueError, match=r"keys\['x'\]"):
        fake_spec(keys={"x": ("nope", "a")})
    with pytest.raises(TypeError, match="ProviderSpec"):
        cm.register("fakecloud")
    assert cm.providers() == BUILTINS


def test_builtin_detection_is_unaffected_by_a_runtime_provider(imds, registered, dmi):
    cm.register(fake_spec())
    dmi("Google Compute Engine")
    imds.add("GET", "http://metadata.google.internal/computeMetadata/v1/", "ok")
    assert cm.detect_provider() == "google"
