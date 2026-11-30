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

import urllib.error

import pytest

from cloud_metadata import engine
from cloud_metadata.errors import MetadataUnavailable
from cloud_metadata.providers._spec import Auth, Document, ProviderSpec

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


def aws_like_spec(**overrides):
    return make_spec(
        name="aws-like",
        base_urls=(V4, V6),
        request_headers={},
        auth=Auth(
            method="PUT",
            path="/latest/api/token",
            request_headers={"X-aws-ec2-metadata-token-ttl-seconds": "60"},
            apply_header="X-aws-ec2-metadata-token",
        ),
        **overrides,
    )


def alibaba_like_spec():
    return make_spec(
        name="alibaba-like",
        base_urls=("http://100.100.100.200",),
        request_headers={},
        auth=Auth(
            method="PUT",
            path="/latest/api/token",
            request_headers={"X-aliyun-ecs-metadata-token-ttl-seconds": "21600"},
            apply_header="X-aliyun-ecs-metadata-token",
        ),
    )


TOKEN_URL = f"{V4}/latest/api/token"


def test_aws_token_flow_sends_token_on_later_requests(imds):
    imds.add("PUT", TOKEN_URL, "tok-1\n")
    imds.add("GET", f"{V4}/hostname", "h")
    spec = aws_like_spec()
    assert engine.request(spec, "/hostname").body == "h"
    token_headers = imds.headers_of(0)
    assert imds.calls[0].get_method() == "PUT"
    assert token_headers["x-aws-ec2-metadata-token-ttl-seconds"] == "60"
    assert imds.headers_of(1)["x-aws-ec2-metadata-token"] == "tok-1"


def test_alibaba_token_flow(imds):
    base = "http://100.100.100.200"
    imds.add("PUT", f"{base}/latest/api/token", "ali-tok")
    imds.add("GET", f"{base}/hostname", "ali-host")
    assert engine.request(alibaba_like_spec(), "/hostname").body == "ali-host"
    assert imds.headers_of(1)["x-aliyun-ecs-metadata-token"] == "ali-tok"


def test_token_is_requested_once_and_reused(imds):
    imds.add("PUT", TOKEN_URL, "tok-1")
    imds.add("GET", f"{V4}/a", "a")
    imds.add("GET", f"{V4}/b", "b")
    spec = aws_like_spec()
    engine.request(spec, "/a")
    engine.request(spec, "/b")
    assert imds.count("PUT") == 1


def test_static_headers_are_sent_with_token_request_and_requests(imds):
    spec = aws_like_spec()
    spec = make_spec(
        name="hdr",
        base_urls=(V4,),
        request_headers={"X-Static": "1"},
        auth=spec.auth,
    )
    imds.add("PUT", TOKEN_URL, "t")
    imds.add("GET", f"{V4}/a", "a")
    engine.request(spec, "/a")
    assert imds.headers_of(0)["x-static"] == "1"
    assert imds.headers_of(1)["x-static"] == "1"


def test_token_request_falls_through_base_urls(imds):
    imds.add("PUT", f"{V6}/latest/api/token", "tok-6")
    imds.add("GET", f"{V6}/a", "a")
    assert engine.request(aws_like_spec(), "/a").body == "a"
    assert imds.headers_of(imds.count() - 1)["x-aws-ec2-metadata-token"] == "tok-6"


def test_expired_token_is_refetched_once(imds):
    imds.add("PUT", TOKEN_URL, "old")
    imds.add("PUT", TOKEN_URL, "new")
    imds.add("GET", f"{V4}/a", status=401)
    imds.add("GET", f"{V4}/a", "a")
    assert engine.request(aws_like_spec(), "/a").body == "a"
    assert imds.count("PUT") == 2
    assert imds.headers_of(imds.count() - 1)["x-aws-ec2-metadata-token"] == "new"


def test_persistent_401_with_token_is_raised(imds):
    imds.add("PUT", TOKEN_URL, "tok")
    imds.add("GET", f"{V4}/a", status=401)
    with pytest.raises(MetadataUnavailable, match="HTTP 401"):
        engine.request(aws_like_spec(), "/a")
    assert imds.count("PUT") == 2


def test_other_http_error_with_token_is_not_retried(imds):
    imds.add("PUT", TOKEN_URL, "tok")
    imds.add("GET", f"{V4}/a", status=404)
    with pytest.raises(MetadataUnavailable, match="HTTP 404"):
        engine.request(aws_like_spec(), "/a")
    assert imds.count("PUT") == 1


@pytest.mark.parametrize(
    "token_outcome",
    [{"status": 403}, {"status": 404}, {}, {"body": "  "}],
    ids=["forbidden", "not-found", "unreachable", "empty-token"],
)
def test_falls_back_to_plain_request_when_token_fails(imds, token_outcome):
    if token_outcome:
        imds.add("PUT", TOKEN_URL, **token_outcome)
    imds.add("GET", f"{V4}/a", "plain")
    assert engine.request(aws_like_spec(), "/a").body == "plain"
    assert "x-aws-ec2-metadata-token" not in imds.headers_of(imds.count() - 1)


def test_token_failure_is_cached_so_later_requests_skip_it(imds):
    imds.add("PUT", TOKEN_URL, status=403)
    imds.add("GET", f"{V4}/a", "a")
    imds.add("GET", f"{V4}/b", "b")
    spec = aws_like_spec()
    engine.request(spec, "/a")
    engine.request(spec, "/b")
    assert imds.count("PUT") == 1


def test_clear_cache_drops_token(imds):
    imds.add("PUT", TOKEN_URL, "t")
    imds.add("GET", f"{V4}/a", "a")
    spec = aws_like_spec()
    engine.request(spec, "/a")
    engine.clear_cache()
    engine.request(spec, "/a")
    assert imds.count("PUT") == 2


def test_spec_without_auth_never_sends_token_request(imds):
    imds.add("GET", f"{BASE}/a", "a")
    engine.request(make_spec(), "/a")
    assert imds.count("PUT") == 0


def test_request_supports_other_methods(imds):
    imds.add("POST", f"{BASE}/a", "posted")
    assert engine.request(make_spec(), "/a", method="POST").body == "posted"


def test_fetch_document_uses_token_flow(imds):
    imds.add("PUT", TOKEN_URL, "tok")
    imds.add("GET", f"{V4}/identity", '{"a": 1}')
    spec = aws_like_spec()
    assert engine.fetch_document(spec, "identity") == {"a": 1}
    assert imds.headers_of(1)["x-aws-ec2-metadata-token"] == "tok"


@pytest.mark.parametrize(
    "timeout_error",
    [TimeoutError("timed out"), urllib.error.URLError(TimeoutError("timed out"))],
    ids=["timeout", "urlerror-timeout"],
)
@pytest.mark.parametrize("status", [401, 403])
def test_hop_limit_message_after_token_timeout_and_rejected_plain_request(
    imds, timeout_error, status
):
    imds.add("PUT", TOKEN_URL, error=timeout_error)
    imds.add("PUT", f"{V6}/latest/api/token", error=timeout_error)
    imds.add("GET", f"{V4}/a", status=status)
    with pytest.raises(MetadataUnavailable, match="hop limit") as info:
        engine.request(aws_like_spec(), "/a")
    assert info.value.status == status
    assert f"HTTP {status}" in str(info.value)


def test_hop_limit_message_not_shown_when_plain_request_works(imds):
    imds.add("PUT", TOKEN_URL, error=TimeoutError("timed out"))
    imds.add("PUT", f"{V6}/latest/api/token", error=TimeoutError("timed out"))
    imds.add("GET", f"{V4}/a", "ok")
    assert engine.request(aws_like_spec(), "/a").body == "ok"


def test_no_hop_limit_message_when_token_failed_for_another_reason(imds):
    imds.add("PUT", TOKEN_URL, status=403)
    imds.add("GET", f"{V4}/a", status=401)
    with pytest.raises(MetadataUnavailable) as info:
        engine.request(aws_like_spec(), "/a")
    assert "hop limit" not in str(info.value)


def test_no_hop_limit_message_for_other_plain_request_errors(imds):
    imds.add("PUT", TOKEN_URL, error=TimeoutError("timed out"))
    imds.add("PUT", f"{V6}/latest/api/token", error=TimeoutError("timed out"))
    imds.add("GET", f"{V4}/a", status=404)
    with pytest.raises(MetadataUnavailable) as info:
        engine.request(aws_like_spec(), "/a")
    assert "hop limit" not in str(info.value)


def test_hop_limit_message_applies_to_later_requests_too(imds):
    imds.add("PUT", TOKEN_URL, error=TimeoutError("timed out"))
    imds.add("PUT", f"{V6}/latest/api/token", error=TimeoutError("timed out"))
    imds.add("GET", f"{V4}/a", status=401)
    spec = aws_like_spec()
    for _ in range(2):
        with pytest.raises(MetadataUnavailable, match="hop limit"):
            engine.request(spec, "/a")
