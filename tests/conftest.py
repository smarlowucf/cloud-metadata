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

"""Shared test helpers. No test may touch the network."""

import io
import urllib.error
from pathlib import Path

import pytest

from cloud_metadata import _http, detect, engine


class FakeResponse:
    def __init__(self, body, status=200):
        self.status = status
        self._body = body

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


FIXTURES = Path(__file__).parent / "fixtures"


class FakeImds:
    """Routes requests by ``(method, url)``.

    Routes can be a body, an exception, or a list of those that are used one
    after another (the last one repeats). Unrouted URLs are unreachable.
    """

    def __init__(self):
        self.routes = {}
        self.required_headers = {}
        self.calls = []
        self.fixtures_root = FIXTURES

    def add(  # noqa: PLR0913
        self, method, url, body="", *, status=200, error=None, require_header=None
    ):
        """Add an outcome for ``(method, url)``.

        With ``require_header``, a request without that header gets a 401, like
        an IMDSv2-only instance answering an unauthenticated request.
        """
        outcome = error if error is not None else (status, body)
        self.routes.setdefault((method, url), []).append(outcome)
        if require_header:
            self.required_headers[(method, url)] = require_header

    def add_fixture(self, method, url, provider, filename, **kwargs):
        """Serve ``tests/fixtures/<provider>/<filename>`` for ``(method, url)``."""
        body = (self.fixtures_root / provider / filename).read_text()
        self.add(method, url, body, **kwargs)

    def count(self, method=None, url=None):
        return sum(
            1
            for req in self.calls
            if (method is None or req.get_method() == method)
            and (url is None or req.full_url == url)
        )

    def headers_of(self, index):
        return {k.lower(): v for k, v in self.calls[index].header_items()}

    def open(self, req, timeout=None):
        self.calls.append(req)
        key = (req.get_method(), req.full_url)
        outcomes = self.routes.get(key)
        if not outcomes:
            raise urllib.error.URLError(f"unreachable: {key}")
        required = self.required_headers.get(key)
        if required and not req.get_header(required.capitalize()):
            raise urllib.error.HTTPError(
                req.full_url, 401, "Unauthorized", {}, io.BytesIO(b"")
            )
        outcome = outcomes.pop(0) if len(outcomes) > 1 else outcomes[0]
        if isinstance(outcome, BaseException):
            raise outcome
        status, body = outcome
        if status >= 400:
            raise urllib.error.HTTPError(
                req.full_url, status, "error", {}, io.BytesIO(b"")
            )
        return FakeResponse(body.encode(), status)


@pytest.fixture
def imds(monkeypatch):
    fake = FakeImds()
    monkeypatch.setattr(_http, "_OPENER", fake)
    return fake


@pytest.fixture(autouse=True)
def _clean_caches():
    engine.clear_cache()
    detect.clear_cache()
    yield
    engine.clear_cache()
    detect.clear_cache()
