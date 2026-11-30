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

"""Fetch metadata documents and resolve standard keys for a provider."""

import json
from collections.abc import Mapping

from cloud_metadata import _http
from cloud_metadata.errors import MetadataUnavailable
from cloud_metadata.providers._spec import Document, ProviderSpec

# Per provider name: the base URL that answered last, tried first next time.
_working_base_url: dict[str, str] = {}


def clear_cache() -> None:
    """Forget everything learned about providers in this process."""
    _working_base_url.clear()


def _ordered_base_urls(spec: ProviderSpec) -> list[str]:
    urls = list(spec.base_urls)
    last = _working_base_url.get(spec.name)
    if last in urls:
        urls.remove(last)
        urls.insert(0, last)
    return urls


def _get(
    spec: ProviderSpec,
    path: str,
    headers: Mapping[str, str],
    timeout: float,
) -> _http.Response:
    """GET ``path`` from the first base URL that answers.

    Only connection-level failures move on to the next base URL. If a service
    answers with an HTTP error, that error is raised straight away, because
    the other base URLs lead to the same service.
    """
    urls = _ordered_base_urls(spec)
    if not urls:
        msg = f"{spec.name}: no base_urls to query"
        raise MetadataUnavailable(msg)
    last_error: MetadataUnavailable | None = None
    for base_url in urls:
        try:
            response = _http.request(
                "GET", _http.join_url(base_url, path), headers, timeout
            )
        except MetadataUnavailable as err:
            if err.status is not None:
                raise
            last_error = err
            continue
        _working_base_url[spec.name] = base_url
        return response
    msg = f"{spec.name}: no metadata service reachable ({last_error})"
    raise MetadataUnavailable(msg) from last_error


def fetch_document(
    spec: ProviderSpec, name: str, *, timeout: float = _http.DEFAULT_TIMEOUT
) -> object:
    """Fetch one named document, trying the provider's base URLs in order.

    Returns the parsed body for a ``json`` document and the stripped body for a
    ``text`` document.

    Raises:
        KeyError: If the spec has no document called ``name``.
        MetadataUnavailable: If no base URL answers, the service returns an
            HTTP error or a JSON body is invalid.
    """
    document = spec.documents[name]
    response = _get(spec, document.path, spec.request_headers, timeout)
    return _parse(spec, name, document, response.body)


def _parse(spec: ProviderSpec, name: str, document: Document, body: str) -> object:
    if document.format == "text":
        return body.strip()
    try:
        return json.loads(body)
    except json.JSONDecodeError as err:
        msg = f"{spec.name}: document {name!r} is not valid JSON: {err}"
        raise MetadataUnavailable(msg) from err
