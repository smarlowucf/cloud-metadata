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

import subprocess
import sys

import pytest

import cloud_metadata as cm
from cloud_metadata import registry
from cloud_metadata.providers._spec import Document, Probe, ProviderSpec

BASE = "http://fake.test"


@pytest.fixture
def cloud(imds, monkeypatch, tmp_path):
    """A fake provider, registered for the test, that is detected through DMI."""
    spec = ProviderSpec(
        name="fakecloud",
        dmi_match=("fakecloud",),
        probes=(Probe("/probe"),),
        base_urls=(BASE,),
        documents={
            "instance": Document("/instance", "json"),
            "hostname": Document("/hostname", "text"),
        },
        keys={
            "instance-id": ("instance", "id"),
            "region": ("instance", "region"),
            "hostname": ("hostname", None),
            "custom": ("instance", "custom"),
        },
    )
    monkeypatch.setattr(registry, "_registry", {})
    monkeypatch.setattr(registry, "_callbacks", list(registry._callbacks))
    registry.register(spec)
    (tmp_path / "sys_vendor").write_text("FakeCloud Inc")
    monkeypatch.setenv("DMI_DIR_PATH", str(tmp_path))
    monkeypatch.delenv("CLOUD_METADATA_PROVIDER", raising=False)
    imds.add("GET", f"{BASE}/probe", "ok")
    imds.add("GET", f"{BASE}/instance", '{"id": "i-1", "region": "r-1", "custom": 7}')
    imds.add("GET", f"{BASE}/hostname", "host-1\n")
    return imds


def test_public_names():
    for name in (
        "detect_provider",
        "get",
        "query",
        "raw",
        "keys",
        "providers",
        "register",
        "unregister",
        "clear_cache",
    ):
        assert callable(getattr(cm, name))
        assert name in cm.__all__


def test_all_names_exist():
    for name in cm.__all__:
        assert hasattr(cm, name), name


def test_providers_lists_builtins_in_order():
    assert cm.providers() == ("amazon", "microsoft", "google", "oracle", "alibaba")


def test_detect_provider(cloud):
    assert cm.detect_provider() == "fakecloud"


def test_get_uses_detected_provider(cloud):
    assert cm.get("instance-id") == "i-1"
    assert cm.get("hostname") == "host-1"


def test_get_with_explicit_provider_does_not_detect(cloud):
    assert cm.get("region", provider="fakecloud") == "r-1"
    assert cloud.count("GET", f"{BASE}/probe") == 0


def test_get_unknown_provider(cloud):
    with pytest.raises(cm.ProviderNotDetected, match="'nope'"):
        cm.get("region", provider="nope")


def test_get_unmapped_key(cloud):
    with pytest.raises(cm.KeyNotAvailable):
        cm.get("public-ipv4")


def test_get_not_detected(imds, monkeypatch, tmp_path):
    monkeypatch.setattr(registry, "_registry", {})
    monkeypatch.setenv("DMI_DIR_PATH", str(tmp_path))
    monkeypatch.delenv("CLOUD_METADATA_PROVIDER", raising=False)
    with pytest.raises(cm.ProviderNotDetected):
        cm.get("region")


def test_timeout_is_passed_through(cloud):
    seen = []
    original = cloud.open

    def open_(req, timeout=None):
        seen.append(timeout)
        return original(req, timeout)

    cloud.open = open_
    cm.get("region", provider="fakecloud", timeout=7)
    assert seen == [7]


def test_default_timeout_is_two_seconds(cloud):
    seen = []
    original = cloud.open

    def open_(req, timeout=None):
        seen.append(timeout)
        return original(req, timeout)

    cloud.open = open_
    cm.get("region", provider="fakecloud")
    assert seen == [2.0]


def test_query_defaults_to_primary_document(cloud):
    assert cm.query("id") == "i-1"
    assert cm.query("custom") == 7


def test_query_named_document_and_provider(cloud):
    assert cm.query("region", provider="fakecloud") == "r-1"
    assert cm.query("length(@)", document="hostname") is not None


def test_query_invalid_expression(cloud):
    with pytest.raises(cm.InvalidExpression, match="invalid expression"):
        cm.query("id[")


def test_query_unknown_document(cloud):
    with pytest.raises(cm.DocumentNotFound):
        cm.query("id", document="nope")


def test_raw_returns_documents(cloud):
    assert cm.raw() == {"id": "i-1", "region": "r-1", "custom": 7}
    assert cm.raw(document="hostname") == "host-1"


def test_keys_standard_first_then_custom(cloud):
    assert cm.keys() == ("instance-id", "region", "hostname", "custom")


def test_keys_for_builtin_does_not_use_the_network(imds):
    assert cm.keys(provider="oracle") == (
        "instance-id",
        "instance-type",
        "region",
        "zone",
        "private-ipv4",
        "private-ipv6",
        "ipv6",
        "hostname",
        "image-id",
    )
    assert imds.count() == 0


def test_register_and_unregister_through_the_api(cloud):
    other = ProviderSpec(name="other")
    cm.register(other)
    assert cm.providers() == ("fakecloud", "other")
    with pytest.raises(ValueError, match="already registered"):
        cm.register(other)
    cm.register(other, replace=True)
    cm.unregister("other")
    assert cm.providers() == ("fakecloud",)


def test_importing_the_package_does_not_load_jmespath():
    result = subprocess.run(
        [
            sys.executable,
            "-c",
            "import sys, cloud_metadata\n"
            "assert 'jmespath' not in sys.modules\n"
            "cloud_metadata.providers()\n"
            "assert 'jmespath' not in sys.modules\n",
        ],
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr


def test_clear_cache_makes_the_next_call_fetch_again(cloud):
    # The service answers host-1 first and host-2 afterwards.
    cloud.add("GET", f"{BASE}/hostname", "host-2\n")
    assert cm.get("hostname") == "host-1"
    assert cm.get("hostname") == "host-1"
    cm.clear_cache()
    assert cm.get("hostname") == "host-2"
