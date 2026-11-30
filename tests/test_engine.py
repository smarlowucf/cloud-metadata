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

from cloud_metadata import engine
from cloud_metadata.errors import MetadataUnavailable
from cloud_metadata.providers._spec import Document, ProviderSpec

BASE = "http://169.254.169.254"


def make_spec(**overrides):
    fields = {
        "name": "fake",
        "base_urls": (BASE,),
        "request_headers": {"Metadata": "true"},
        "documents": {
            "identity": Document("/identity", "json"),
            "hostname": Document("/hostname", "text"),
        },
    }
    fields.update(overrides)
    return ProviderSpec(**fields)


def test_fetch_json_document(imds):
    imds.add("GET", f"{BASE}/identity", '{"instanceId": "i-1", "n": [1, 2]}')
    assert engine.fetch_document(make_spec(), "identity") == {
        "instanceId": "i-1",
        "n": [1, 2],
    }


def test_fetch_text_document_is_stripped(imds):
    imds.add("GET", f"{BASE}/hostname", "  host-1.example\n")
    assert engine.fetch_document(make_spec(), "hostname") == "host-1.example"


def test_static_request_headers_are_sent(imds):
    imds.add("GET", f"{BASE}/hostname", "h")
    engine.fetch_document(make_spec(), "hostname")
    assert imds.headers_of(0) == {"metadata": "true"}


def test_invalid_json_is_metadata_unavailable(imds):
    imds.add("GET", f"{BASE}/identity", "<html>not json</html>")
    with pytest.raises(MetadataUnavailable, match=r"'identity'.*not valid JSON"):
        engine.fetch_document(make_spec(), "identity")


def test_http_error_is_metadata_unavailable(imds):
    imds.add("GET", f"{BASE}/identity", status=404)
    with pytest.raises(MetadataUnavailable, match="HTTP 404") as info:
        engine.fetch_document(make_spec(), "identity")
    assert info.value.status == 404


def test_unknown_document_raises_key_error():
    with pytest.raises(KeyError):
        engine.fetch_document(make_spec(), "nope")


def test_spec_without_base_urls_is_metadata_unavailable():
    with pytest.raises(MetadataUnavailable, match="no base_urls"):
        engine.fetch_document(make_spec(base_urls=()), "identity")


V4 = "http://169.254.169.254"
V6 = "http://[fd00:ec2::254]"
DNS = "http://metadata.example.internal"


def test_falls_back_through_ipv4_ipv6_and_dns(imds):
    spec = make_spec(base_urls=(V4, V6, DNS))
    imds.add("GET", f"{DNS}/hostname", "from-dns")
    assert engine.fetch_document(spec, "hostname") == "from-dns"
    assert [req.full_url for req in imds.calls] == [
        f"{V4}/hostname",
        f"{V6}/hostname",
        f"{DNS}/hostname",
    ]


def test_all_base_urls_failing_reports_last_error(imds):
    spec = make_spec(base_urls=(V4, V6))
    with pytest.raises(MetadataUnavailable, match="no metadata service") as info:
        engine.fetch_document(spec, "hostname")
    assert V6 in str(info.value)
    assert isinstance(info.value.__cause__, MetadataUnavailable)
    assert info.value.status is None


def test_last_working_base_url_is_tried_first_next_time(imds):
    spec = make_spec(base_urls=(V4, V6))
    imds.add("GET", f"{V6}/hostname", "h")
    imds.add("GET", f"{V6}/identity", "{}")
    engine.fetch_document(spec, "hostname")
    imds.calls.clear()
    engine.fetch_document(spec, "identity")
    assert [req.full_url for req in imds.calls] == [f"{V6}/identity"]


def test_clear_cache_forgets_working_base_url(imds):
    spec = make_spec(base_urls=(V4, V6))
    imds.add("GET", f"{V6}/hostname", "h")
    engine.fetch_document(spec, "hostname")
    engine.clear_cache()
    imds.calls.clear()
    engine.fetch_document(spec, "hostname")
    assert imds.calls[0].full_url == f"{V4}/hostname"


def test_http_error_does_not_try_other_base_urls(imds):
    spec = make_spec(base_urls=(V4, V6))
    imds.add("GET", f"{V4}/hostname", status=404)
    imds.add("GET", f"{V6}/hostname", "h")
    with pytest.raises(MetadataUnavailable, match="HTTP 404"):
        engine.fetch_document(spec, "hostname")
    assert imds.count() == 1
