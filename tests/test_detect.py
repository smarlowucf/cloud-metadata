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

import logging
import subprocess

import pytest

from cloud_metadata import detect, providers
from cloud_metadata.errors import ProviderNotDetected
from cloud_metadata.providers._spec import Probe, ProviderSpec

V4 = "http://169.254.169.254"


def fake(name, dmi, port):
    return ProviderSpec(
        name=name,
        dmi_match=dmi,
        probes=(Probe("/probe"),),
        base_urls=(f"http://{name}.test:{port}",),
    )


A = fake("alpha", ("alpha-vendor",), 1)
B = fake("beta", ("beta-vendor",), 2)
C = fake("gamma", ("gamma-vendor",), 3)


def url(spec):
    return f"{spec.base_urls[0]}/probe"


@pytest.fixture(autouse=True)
def world(monkeypatch, tmp_path):
    """Three fake providers, an empty DMI directory and no dmidecode."""
    monkeypatch.setattr(providers, "_registry", {s.name: s for s in (A, B, C)})
    monkeypatch.setattr(providers, "_callbacks", list(providers._callbacks))
    monkeypatch.setenv("DMI_DIR_PATH", str(tmp_path))
    monkeypatch.delenv(detect.PROVIDER_ENV, raising=False)
    monkeypatch.setattr(detect, "_detected", None)
    runs = []

    def no_dmidecode(*args, **kwargs):
        runs.append(args[0])
        raise FileNotFoundError("dmidecode")

    monkeypatch.setattr(subprocess, "run", no_dmidecode)
    return type("World", (), {"dmi": tmp_path, "dmidecode_runs": runs})


def set_dmi(world, vendor):
    (world.dmi / "sys_vendor").write_text(vendor)


def set_dmidecode(monkeypatch, stdout=b"", returncode=0, error=None):
    calls = []

    def run(cmd, **kwargs):
        calls.append((cmd, kwargs))
        if error:
            raise error
        return subprocess.CompletedProcess(cmd, returncode, stdout=stdout)

    monkeypatch.setattr(subprocess, "run", run)
    return calls


# -- override ---------------------------------------------------------------


def test_env_override_wins_and_makes_no_requests(monkeypatch, imds, world):
    monkeypatch.setenv(detect.PROVIDER_ENV, "beta")
    set_dmi(world, "alpha-vendor")
    assert detect.detect_provider() == "beta"
    assert imds.count() == 0


def test_env_override_must_be_registered(monkeypatch):
    monkeypatch.setenv(detect.PROVIDER_ENV, "nope")
    with pytest.raises(ProviderNotDetected, match="unknown provider 'nope'"):
        detect.detect_provider()


def test_env_override_is_not_cached(monkeypatch):
    monkeypatch.setenv(detect.PROVIDER_ENV, "beta")
    assert detect.detect_provider() == "beta"
    monkeypatch.setenv(detect.PROVIDER_ENV, "gamma")
    assert detect.detect_provider() == "gamma"


def test_empty_override_is_ignored(monkeypatch, imds, world):
    monkeypatch.setenv(detect.PROVIDER_ENV, "")
    set_dmi(world, "alpha-vendor")
    imds.add("GET", url(A), "ok")
    assert detect.detect_provider() == "alpha"


# -- DMI first --------------------------------------------------------------


def test_dmi_match_confirmed_by_imds_probes_only_that_provider(imds, world):
    set_dmi(world, "Beta-Vendor Inc")
    imds.add("GET", url(B), "ok")
    assert detect.detect_provider() == "beta"
    assert [r.full_url for r in imds.calls] == [url(B)]


def test_dmi_match_trusted_when_probes_fail_and_warns(imds, world, caplog):
    set_dmi(world, "gamma-vendor")
    with caplog.at_level(logging.WARNING, logger="cloud_metadata.detect"):
        assert detect.detect_provider() == "gamma"
    assert "DMI identifies gamma" in caplog.text
    assert "trusting DMI" in caplog.text


def test_dmi_match_with_confirmation_does_not_warn(imds, world, caplog):
    set_dmi(world, "alpha-vendor")
    imds.add("GET", url(A), "ok")
    with caplog.at_level(logging.WARNING, logger="cloud_metadata.detect"):
        detect.detect_provider()
    assert caplog.text == ""


@pytest.mark.parametrize(
    ("vendor", "name"),
    [("alpha-vendor", "alpha"), ("beta-vendor", "beta"), ("gamma-vendor", "gamma")],
)
def test_each_cloud_is_detected_through_dmi(imds, world, vendor, name):
    set_dmi(world, vendor)
    assert detect.detect_provider() == name


# -- IMDS fallback ----------------------------------------------------------


def test_inconclusive_dmi_probes_every_provider_in_registry_order(imds, world):
    set_dmi(world, "QEMU")
    imds.add("GET", url(C), "ok")
    assert detect.detect_provider() == "gamma"
    assert [r.full_url for r in imds.calls] == [url(A), url(B), url(C)]


def test_first_probe_match_in_registry_order_wins(imds, world):
    imds.add("GET", url(B), "ok")
    imds.add("GET", url(C), "ok")
    assert detect.detect_provider() == "beta"
    assert [r.full_url for r in imds.calls] == [url(A), url(B)]


@pytest.mark.parametrize("name", ["alpha", "beta", "gamma"])
def test_each_cloud_is_detected_through_imds(imds, name):
    spec = providers.get_spec(name)
    imds.add("GET", url(spec), "ok")
    assert detect.detect_provider() == name


# -- dmidecode --------------------------------------------------------------


def test_dmidecode_is_used_after_imds_fails(monkeypatch, imds):
    calls = set_dmidecode(monkeypatch, b"Beta-Vendor\n")
    assert detect.detect_provider() == "beta"
    cmd, kwargs = calls[0]
    assert cmd == ["dmidecode", "-s", "system-manufacturer"]
    assert kwargs["timeout"] == detect.DMIDECODE_TIMEOUT
    assert "shell" not in kwargs


def test_dmidecode_not_run_when_imds_matches(monkeypatch, imds):
    calls = set_dmidecode(monkeypatch, b"gamma-vendor")
    imds.add("GET", url(A), "ok")
    assert detect.detect_provider() == "alpha"
    assert calls == []


@pytest.mark.parametrize(
    "outcome",
    [
        {"error": FileNotFoundError("no dmidecode")},
        {"error": PermissionError("not root")},
        {"error": subprocess.TimeoutExpired("dmidecode", 5)},
        {"returncode": 1, "stdout": b"gamma-vendor"},
        {"stdout": b"Dell Inc."},
        {"stdout": b"\xff\xfe"},
    ],
    ids=["missing", "permission", "timeout", "nonzero", "no-match", "bad-bytes"],
)
def test_dmidecode_failures_mean_not_detected(monkeypatch, imds, outcome):
    set_dmidecode(monkeypatch, **outcome)
    with pytest.raises(ProviderNotDetected):
        detect.detect_provider()


# -- unknown ----------------------------------------------------------------


def test_nothing_matches_raises_with_hint(imds):
    with pytest.raises(ProviderNotDetected) as info:
        detect.detect_provider()
    message = str(info.value)
    assert "alpha, beta, gamma" in message
    assert detect.PROVIDER_ENV in message


def test_empty_registry_raises(monkeypatch, imds):
    monkeypatch.setattr(providers, "_registry", {})
    with pytest.raises(ProviderNotDetected, match="registered: none"):
        detect.detect_provider()


def test_failed_detection_is_not_cached(imds):
    with pytest.raises(ProviderNotDetected):
        detect.detect_provider()
    imds.add("GET", url(B), "ok")
    assert detect.detect_provider() == "beta"


# -- cache ------------------------------------------------------------------


def test_result_is_cached_for_the_process(imds):
    imds.add("GET", url(B), "ok")
    assert detect.detect_provider() == "beta"
    count = imds.count()
    assert detect.detect_provider() == "beta"
    assert imds.count() == count


def test_register_clears_detection_cache(imds):
    imds.add("GET", url(B), "ok")
    assert detect.detect_provider() == "beta"
    providers.register(fake("delta", ("delta-vendor",), 4))
    imds.routes.clear()
    imds.add("GET", url(C), "ok")
    assert detect.detect_provider() == "gamma"


def test_unregister_clears_detection_cache(imds):
    imds.add("GET", url(B), "ok")
    imds.add("GET", url(C), "ok")
    assert detect.detect_provider() == "beta"
    providers.unregister("beta")
    assert detect.detect_provider() == "gamma"


def test_timeout_is_passed_to_probes(imds):
    seen = []
    original = imds.open

    def open_(req, timeout=None):
        seen.append(timeout)
        return original(req, timeout)

    imds.open = open_
    with pytest.raises(ProviderNotDetected):
        detect.detect_provider(timeout=0.25)
    assert seen
    assert set(seen) == {0.25}
