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

"""Small HTTP helper for talking to instance metadata services.

Only the ``http`` scheme is used. Metadata services are link-local and do not
speak TLS.
"""

import http.client
import urllib.error
import urllib.request
from collections.abc import Mapping
from typing import NamedTuple
from urllib.parse import urlsplit

from cloud_metadata.errors import MetadataUnavailable

DEFAULT_TIMEOUT = 2.0

# Metadata services are link-local, so a proxy from the environment
# (``http_proxy`` and friends) must never be used.
_OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}))


class Response(NamedTuple):
    """A successful (2xx) response."""

    status: int
    body: str


def check_scheme(url: str) -> None:
    """Raise ``ValueError`` unless ``url`` is an ``http`` URL."""
    scheme = urlsplit(url).scheme
    if scheme != "http":
        msg = f"only http URLs are allowed, got {url!r}"
        raise ValueError(msg)


def join_url(base_url: str, path: str) -> str:
    """Join an IMDS base URL and an absolute path.

    The base URL can use an IPv4 address, an IPv6 address in brackets, or a
    DNS name. A trailing ``/`` on the base URL is ignored.
    """
    check_scheme(base_url)
    if not path.startswith("/"):
        msg = f"path must start with '/', got {path!r}"
        raise ValueError(msg)
    return base_url.rstrip("/") + path


def request(
    method: str,
    url: str,
    headers: Mapping[str, str] | None = None,
    timeout: float = DEFAULT_TIMEOUT,
) -> Response:
    """Send one request and return the response.

    Raises:
        ValueError: If ``url`` is not an ``http`` URL.
        MetadataUnavailable: If the service is unreachable, times out, sends an
            undecodable body or answers with an HTTP error. For an HTTP error
            the exception has the status code in ``status``.
    """
    check_scheme(url)
    # The scheme was checked above, so S310 does not apply.
    req = urllib.request.Request(  # noqa: S310
        url, headers=dict(headers or {}), method=method
    )
    try:
        with _OPENER.open(req, timeout=timeout) as resp:
            status = resp.status
            body = resp.read().decode("utf-8")
    except urllib.error.HTTPError as err:
        err.close()
        msg = f"{method} {url} returned HTTP {err.code}"
        raise MetadataUnavailable(msg, status=err.code) from err
    except (urllib.error.URLError, OSError, http.client.HTTPException) as err:
        msg = f"{method} {url} failed: {err}"
        raise MetadataUnavailable(msg) from err
    except UnicodeDecodeError as err:
        msg = f"{method} {url} returned a body that is not UTF-8"
        raise MetadataUnavailable(msg) from err
    return Response(status, body)
