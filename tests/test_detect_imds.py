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

from cloud_metadata import detect
from cloud_metadata.providers._spec import Auth, Probe, ProviderSpec

V4 = "http://169.254.169.254"
V6 = "http://[fd00:ec2::254]"


def aws_spec():
    return ProviderSpec(
        name="amazon",
        probes=(Probe("/latest/meta-data/"),),
        base_urls=(V4, V6),
        auth=Auth(
            method="PUT",
            path="/latest/api/token",
            request_headers={"X-aws-ec2-metadata-token-ttl-seconds": "60"},
            apply_header="X-aws-ec2-metadata-token",
        ),
    )


def azure_spec():
    return ProviderSpec(
        name="microsoft",
        probes=(Probe("/metadata/instance?api-version=2021-02-01"),),
        base_urls=(V4, "http://[::ffff:169.254.169.254]"),
        request_headers={"Metadata": "true"},
    )


def test_probe_success(imds):
    imds.add("GET", f"{V4}/metadata/instance?api-version=2021-02-01", "{}")
    assert detect.check_imds(azure_spec()) is True
    assert imds.headers_of(0) == {"metadata": "true"}


def test_unreachable_is_false(imds):
    assert detect.check_imds(azure_spec()) is False


def test_http_error_is_false(imds):
    imds.add("GET", f"{V4}/metadata/instance?api-version=2021-02-01", status=404)
    assert detect.check_imds(azure_spec()) is False


def test_second_base_url_is_used(imds):
    url = "http://[::ffff:169.254.169.254]/metadata/instance?api-version=2021-02-01"
    imds.add("GET", url, "{}")
    assert detect.check_imds(azure_spec()) is True


def test_imdsv2_only_instance_is_detected_through_token_flow(imds):
    imds.add("PUT", f"{V4}/latest/api/token", "tok")
    imds.add(
        "GET",
        f"{V4}/latest/meta-data/",
        "instance-id",
        require_header="X-aws-ec2-metadata-token",
    )
    assert detect.check_imds(aws_spec()) is True
    assert imds.headers_of(1)["x-aws-ec2-metadata-token"] == "tok"


def test_imdsv2_only_instance_without_token_is_not_detected(imds):
    imds.add("PUT", f"{V4}/latest/api/token", status=403)
    imds.add(
        "GET",
        f"{V4}/latest/meta-data/",
        "x",
        require_header="X-aws-ec2-metadata-token",
    )
    assert detect.check_imds(aws_spec()) is False


def test_imdsv1_fallback_is_detected(imds):
    imds.add("PUT", f"{V4}/latest/api/token", status=403)
    imds.add("GET", f"{V4}/latest/meta-data/", "x")
    assert detect.check_imds(aws_spec()) is True


def test_spec_without_probes_is_false(imds):
    assert detect.check_imds(ProviderSpec(name="x", base_urls=(V4,))) is False
    assert imds.count() == 0


def test_later_probe_can_succeed(imds):
    spec = ProviderSpec(
        name="x",
        probes=(Probe("/first"), Probe("/second")),
        base_urls=(V4,),
    )
    imds.add("GET", f"{V4}/second", "ok")
    assert detect.check_imds(spec) is True


@pytest.mark.parametrize("timeout", [0.5, 5])
def test_timeout_is_passed_on(imds, timeout):
    seen = []
    original = imds.open

    def open_(req, timeout=None):
        seen.append(timeout)
        return original(req, timeout)

    imds.open = open_
    detect.check_imds(azure_spec(), timeout=timeout)
    assert set(seen) == {timeout}
