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

from cloud_metadata import _http
from cloud_metadata.errors import MetadataUnavailable
from cloud_metadata.providers._spec import Document, ProviderSpec


def fetch_document(
    spec: ProviderSpec, name: str, *, timeout: float = _http.DEFAULT_TIMEOUT
) -> object:
    """Fetch one named document from the provider's first base URL.

    Returns the parsed body for a ``json`` document and the stripped body for a
    ``text`` document.

    Raises:
        KeyError: If the spec has no document called ``name``.
        MetadataUnavailable: If the request fails or a JSON body is invalid.
    """
    document = spec.documents[name]
    if not spec.base_urls:
        msg = f"{spec.name}: no base_urls to query"
        raise MetadataUnavailable(msg)
    url = _http.join_url(spec.base_urls[0], document.path)
    response = _http.request("GET", url, spec.request_headers, timeout)
    return _parse(spec, name, document, response.body)


def _parse(spec: ProviderSpec, name: str, document: Document, body: str) -> object:
    if document.format == "text":
        return body.strip()
    try:
        return json.loads(body)
    except json.JSONDecodeError as err:
        msg = f"{spec.name}: document {name!r} is not valid JSON: {err}"
        raise MetadataUnavailable(msg) from err
