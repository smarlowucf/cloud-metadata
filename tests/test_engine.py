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

import os
import subprocess
import sys
import urllib.error
from pathlib import Path

import pytest

from cloud_metadata import engine
from cloud_metadata.errors import (
    DocumentNotFound,
    InvalidExpression,
    KeyNotAvailable,
    MetadataUnavailable,
)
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


def test_unknown_document_raises_document_not_found():
    with pytest.raises(DocumentNotFound, match="unknown document 'nope'"):
        engine.fetch_document(make_spec(), "nope")


def test_unknown_document_is_still_a_key_error():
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


def keyed_spec():
    return make_spec(
        documents={
            "identity": Document("/identity", "json"),
            "hostname": Document("/hostname", "text"),
        },
        keys={
            "instance-id": ("identity", "instanceId"),
            "private-ipv4": ("identity", "network[0].ip"),
            "tags": ("identity", "tags"),
            "empty": ("identity", "empty"),
            "missing": ("identity", "nope"),
            "hostname": ("hostname", None),
            "whole": ("identity", None),
            "port": ("identity", "port"),
            "flag": ("identity", "flag"),
        },
    )


IDENTITY = (
    '{"instanceId": "i-1", "network": [{"ip": "10.0.0.5"}], '
    '"tags": ["a", "b"], "empty": "", "port": 8080, "flag": false}'
)


@pytest.fixture
def served(imds):
    imds.add("GET", f"{BASE}/identity", IDENTITY)
    imds.add("GET", f"{BASE}/hostname", "web-1\n")
    return imds


def test_resolve_json_expression(served):
    assert engine.resolve(keyed_spec(), "instance-id") == "i-1"
    assert engine.resolve(keyed_spec(), "private-ipv4") == "10.0.0.5"


def test_resolve_text_document_uses_whole_body(served):
    assert engine.resolve(keyed_spec(), "hostname") == "web-1"


def test_resolve_non_string_values_become_json(served):
    spec = keyed_spec()
    assert engine.resolve(spec, "tags") == '["a","b"]'
    assert engine.resolve(spec, "port") == "8080"
    assert engine.resolve(spec, "flag") == "false"


def test_resolve_whole_json_document(served):
    value = engine.resolve(keyed_spec(), "whole")
    assert '"instanceId":"i-1"' in value


def test_unmapped_key_raises_key_not_available(imds):
    with pytest.raises(KeyNotAvailable, match="'zone' is not available"):
        engine.resolve(keyed_spec(), "zone")
    assert imds.count() == 0


@pytest.mark.parametrize("key", ["empty", "missing"])
def test_empty_or_absent_value_raises_key_not_available(served, key):
    with pytest.raises(KeyNotAvailable, match="no value"):
        engine.resolve(keyed_spec(), key)


def test_whitespace_only_text_is_empty(imds):
    imds.add("GET", f"{BASE}/hostname", "  \n")
    with pytest.raises(KeyNotAvailable, match="no value"):
        engine.resolve(keyed_spec(), "hostname")


def test_http_404_on_document_means_key_not_available(imds):
    imds.add("GET", f"{BASE}/hostname", status=404)
    with pytest.raises(KeyNotAvailable, match="no value"):
        engine.resolve(keyed_spec(), "hostname")


def test_other_failures_stay_metadata_unavailable(imds):
    imds.add("GET", f"{BASE}/hostname", status=500)
    with pytest.raises(MetadataUnavailable):
        engine.resolve(keyed_spec(), "hostname")


def test_documents_are_fetched_once_per_process(served):
    spec = keyed_spec()
    engine.resolve(spec, "instance-id")
    engine.resolve(spec, "private-ipv4")
    engine.resolve(spec, "tags")
    assert served.count("GET", f"{BASE}/identity") == 1


def test_failed_fetch_is_not_cached(imds):
    imds.add("GET", f"{BASE}/hostname", status=500)
    imds.add("GET", f"{BASE}/hostname", "web-1")
    spec = keyed_spec()
    with pytest.raises(MetadataUnavailable):
        engine.resolve(spec, "hostname")
    assert engine.resolve(spec, "hostname") == "web-1"


def test_clear_cache_drops_documents(served):
    spec = keyed_spec()
    engine.resolve(spec, "instance-id")
    engine.clear_cache()
    engine.resolve(spec, "instance-id")
    assert served.count("GET", f"{BASE}/identity") == 2


def test_cache_is_per_provider(imds):
    imds.add("GET", f"{BASE}/hostname", "one")
    first = keyed_spec()
    second = make_spec(
        name="other",
        documents={"hostname": Document("/hostname", "text")},
        keys={"hostname": ("hostname", None)},
    )
    assert engine.resolve(first, "hostname") == "one"
    imds.routes.clear()
    imds.add("GET", f"{BASE}/hostname", "two")
    assert engine.resolve(second, "hostname") == "two"


def test_evaluate_defaults_to_primary_document(served):
    assert engine.evaluate(keyed_spec(), "instanceId") == "i-1"


def test_evaluate_named_document_and_whole_body(served):
    spec = keyed_spec()
    assert engine.evaluate(spec, None, "hostname") == "web-1"
    assert engine.evaluate(spec, None)["instanceId"] == "i-1"


def test_evaluate_returns_raw_values(served):
    assert engine.evaluate(keyed_spec(), "tags") == ["a", "b"]


def test_evaluate_invalid_expression_is_invalid_expression(served):
    with pytest.raises(InvalidExpression, match="invalid expression"):
        engine.evaluate(keyed_spec(), "instanceId[")


def test_evaluate_invalid_expression_is_still_a_value_error(served):
    with pytest.raises(ValueError, match="invalid expression"):
        engine.evaluate(keyed_spec(), "instanceId[")


def test_evaluate_without_documents_is_value_error():
    with pytest.raises(ValueError, match="no documents"):
        engine.evaluate(make_spec(documents={}), "x")


def run_python(code):
    src = Path(engine.__file__).resolve().parents[1]
    env = {"PYTHONPATH": str(src), "PATH": os.environ.get("PATH", "")}
    return subprocess.run(  # noqa: S603
        [sys.executable, "-c", code],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def test_importing_engine_does_not_load_jmespath():
    result = run_python(
        "import sys\n"
        "import cloud_metadata.engine\n"
        "assert 'jmespath' not in sys.modules\n"
    )
    assert result.returncode == 0, result.stderr


def test_whole_body_evaluation_does_not_load_jmespath():
    code = (
        "import sys\n"
        "from cloud_metadata import engine\n"
        "from cloud_metadata.providers._spec import Document, ProviderSpec\n"
        "spec = ProviderSpec(name='x', documents={'d': Document('/d', 'text')})\n"
        "engine._documents[('x', 'd', None)] = 'value'\n"
        "assert engine.evaluate(spec, None) == 'value'\n"
        "assert 'jmespath' not in sys.modules\n"
        "assert engine.evaluate(spec, 'foo') is None\n"
        "assert 'jmespath' in sys.modules\n"
    )
    result = run_python(code)
    assert result.returncode == 0, result.stderr


def test_engine_expressions_can_use_custom_functions(imds):
    imds.add("GET", f"{BASE}/identity", '{"zone": "projects/1/zones/us-central1-a"}')
    spec = make_spec(
        documents={"identity": Document("/identity", "json")},
        keys={
            "zone": ("identity", "basename(zone)"),
            "region": ("identity", "strip_zone_suffix(basename(zone))"),
            "nothing": ("identity", "basename(missing)"),
        },
    )
    assert engine.resolve(spec, "zone") == "us-central1-a"
    assert engine.resolve(spec, "region") == "us-central1"
    with pytest.raises(KeyNotAvailable):
        engine.resolve(spec, "nothing")


def test_expired_token_that_cannot_be_refetched_falls_back_to_plain_request(imds):
    imds.add("PUT", TOKEN_URL, "old")
    imds.add("PUT", TOKEN_URL, status=403)
    imds.add("GET", f"{V4}/a", status=401)
    imds.add("GET", f"{V4}/a", "plain")
    assert engine.request(aws_like_spec(), "/a").body == "plain"
    assert "x-aws-ec2-metadata-token" not in imds.headers_of(imds.count() - 1)


def mac_spec(**overrides):
    return make_spec(
        documents={
            "mac": Document("/mac", "text"),
            "ipv6s": Document("/net/{mac}/ipv6s", "text", params={"mac": "mac"}),
        },
        keys={"ipv6s": ("ipv6s", None)},
        **overrides,
    )


def test_dependent_path_is_filled_from_another_document(imds):
    imds.add("GET", f"{BASE}/mac", "00:16:3e:0f:aa:bb\n")
    imds.add("GET", f"{BASE}/net/00:16:3e:0f:aa:bb/ipv6s", "[2408::1]")
    assert engine.resolve(mac_spec(), "ipv6s") == "[2408::1]"
    assert [r.full_url for r in imds.calls] == [
        f"{BASE}/mac",
        f"{BASE}/net/00:16:3e:0f:aa:bb/ipv6s",
    ]


def test_dependency_is_fetched_once(imds):
    imds.add("GET", f"{BASE}/mac", "aa")
    imds.add("GET", f"{BASE}/net/aa/ipv6s", "x")
    spec = mac_spec()
    engine.get_document(spec, "ipv6s")
    engine.get_document(spec, "ipv6s")
    engine.get_document(spec, "mac")
    assert imds.count("GET", f"{BASE}/mac") == 1


def test_chained_dependencies(imds):
    spec = make_spec(
        documents={
            "a": Document("/a", "text"),
            "b": Document("/b/{a}", "text", params={"a": "a"}),
            "c": Document("/c/{b}", "text", params={"b": "b"}),
        }
    )
    imds.add("GET", f"{BASE}/a", "1")
    imds.add("GET", f"{BASE}/b/1", "2")
    imds.add("GET", f"{BASE}/c/2", "done")
    assert engine.get_document(spec, "c") == "done"


def test_dependency_value_cannot_change_the_path(imds):
    imds.add("GET", f"{BASE}/mac", "../../secret?x=1 y")
    with pytest.raises(MetadataUnavailable):
        engine.fetch_document(mac_spec(), "ipv6s")
    assert [r.full_url for r in imds.calls][-1].startswith(f"{BASE}/net/..%2F..")


def test_failing_dependency_is_metadata_unavailable(imds):
    imds.add("GET", f"{BASE}/mac", status=500)
    with pytest.raises(MetadataUnavailable, match="HTTP 500"):
        engine.resolve(mac_spec(), "ipv6s")


def test_missing_dependency_means_key_not_available(imds):
    imds.add("GET", f"{BASE}/mac", status=404)
    with pytest.raises(KeyNotAvailable, match="no value"):
        engine.resolve(mac_spec(), "ipv6s")


def test_missing_dependent_document_means_key_not_available(imds):
    imds.add("GET", f"{BASE}/mac", "aa")
    imds.add("GET", f"{BASE}/net/aa/ipv6s", status=404)
    with pytest.raises(KeyNotAvailable, match="no value"):
        engine.resolve(mac_spec(), "ipv6s")


def test_expression_on_a_text_document_uses_the_string(imds):
    imds.add("GET", f"{BASE}/hostname", "[2408::1]\n")
    spec = make_spec(
        documents={"hostname": Document("/hostname", "text")},
        keys={"ip": ("hostname", "first_ipv6(@)"), "none": ("hostname", "first_ipv4")},
    )
    assert engine.resolve(spec, "ip") == "2408::1"
    with pytest.raises(KeyNotAvailable):
        engine.resolve(spec, "none")
