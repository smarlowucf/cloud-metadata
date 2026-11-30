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

import http.client
import io
import urllib.error
import urllib.request

import pytest

from cloud_metadata import _http
from cloud_metadata.errors import MetadataUnavailable


class FakeResponse:
    def __init__(self, body=b"", status=200):
        self.status = status
        self._body = body

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class OpenerRecorder:
    """Stands in for the opener. Set ``result`` to a response or an exception."""

    def __init__(self):
        self.result = FakeResponse(b"ok")
        self.calls = []

    def open(self, req, timeout=None):
        self.calls.append((req, timeout))
        if isinstance(self.result, BaseException):
            raise self.result
        return self.result


@pytest.fixture
def urlopen(monkeypatch):
    recorder = OpenerRecorder()
    monkeypatch.setattr(_http, "_OPENER", recorder)
    return recorder


@pytest.mark.parametrize(
    ("base", "path", "expected"),
    [
        (
            "http://169.254.169.254",
            "/latest/meta-data/",
            "http://169.254.169.254/latest/meta-data/",
        ),
        (
            "http://[fd00:ec2::254]",
            "/latest/meta-data/",
            "http://[fd00:ec2::254]/latest/meta-data/",
        ),
        (
            "http://[::ffff:169.254.169.254]",
            "/metadata/instance?api-version=2021-02-01",
            "http://[::ffff:169.254.169.254]/metadata/instance?api-version=2021-02-01",
        ),
        (
            "http://metadata.google.internal",
            "/computeMetadata/v1/",
            "http://metadata.google.internal/computeMetadata/v1/",
        ),
        ("http://100.100.100.200/", "/latest/meta-data/", None),
    ],
)
def test_join_url(base, path, expected):
    expected = expected or "http://100.100.100.200/latest/meta-data/"
    assert _http.join_url(base, path) == expected


@pytest.mark.parametrize("base", ["https://169.254.169.254", "169.254.169.254", ""])
def test_join_url_rejects_non_http_base(base):
    with pytest.raises(ValueError, match="http"):
        _http.join_url(base, "/x")


def test_join_url_rejects_relative_path():
    with pytest.raises(ValueError, match="start with"):
        _http.join_url("http://169.254.169.254", "x")


@pytest.mark.parametrize(
    "url", ["https://x/y", "file:///etc/passwd", "ftp://x/y", "//x/y", "x"]
)
def test_request_rejects_non_http_without_calling_urlopen(urlopen, url):
    with pytest.raises(ValueError, match="http"):
        _http.request("GET", url)
    assert urlopen.calls == []


def test_request_returns_status_and_body(urlopen):
    urlopen.result = FakeResponse(b"i-123\n", status=200)
    assert _http.request("GET", "http://h/x") == (200, "i-123\n")


def test_request_passes_method_headers_and_timeout(urlopen):
    _http.request("PUT", "http://h/t", {"X-Ttl": "60"}, timeout=5)
    req, timeout = urlopen.calls[0]
    assert req.get_method() == "PUT"
    assert req.full_url == "http://h/t"
    assert req.get_header("X-ttl") == "60"
    assert timeout == 5


def test_request_uses_default_timeout(urlopen):
    _http.request("GET", "http://h/x")
    assert urlopen.calls[0][1] == _http.DEFAULT_TIMEOUT == 2.0


def test_request_without_headers(urlopen):
    _http.request("GET", "http://h/x")
    assert urlopen.calls[0][0].header_items() == []


def test_http_error_keeps_status(urlopen):
    urlopen.result = urllib.error.HTTPError(
        "http://h/x", 403, "Forbidden", {}, io.BytesIO(b"")
    )
    with pytest.raises(MetadataUnavailable, match="HTTP 403") as info:
        _http.request("GET", "http://h/x")
    assert info.value.status == 403


@pytest.mark.parametrize(
    "error",
    [
        urllib.error.URLError("no route to host"),
        TimeoutError("timed out"),
        ConnectionResetError("reset"),
        http.client.RemoteDisconnected("closed"),
        http.client.BadStatusLine("junk"),
    ],
)
def test_connection_failures_map_to_metadata_unavailable(urlopen, error):
    urlopen.result = error
    with pytest.raises(MetadataUnavailable, match="http://h/x") as info:
        _http.request("GET", "http://h/x")
    assert info.value.status is None
    assert info.value.__cause__ is error


def test_undecodable_body_maps_to_metadata_unavailable(urlopen):
    urlopen.result = FakeResponse(b"\xff\xfe")
    with pytest.raises(MetadataUnavailable, match="UTF-8"):
        _http.request("GET", "http://h/x")


def test_opener_has_no_proxy_handlers(monkeypatch):
    # With an empty ProxyHandler, build_opener registers no proxy handler and
    # skips the default one that would read http_proxy from the environment.
    monkeypatch.setenv("http_proxy", "http://proxy.invalid:3128")
    fresh_default = urllib.request.build_opener()
    assert any(
        isinstance(h, urllib.request.ProxyHandler) for h in fresh_default.handlers
    )
    assert not any(
        isinstance(h, urllib.request.ProxyHandler) for h in _http._OPENER.handlers
    )
