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
import logging
import urllib.error
from collections.abc import Mapping
from urllib.parse import quote, urlencode

from cloud_metadata import _http, functions, registry
from cloud_metadata.errors import (
    DocumentNotFound,
    InvalidApiVersion,
    InvalidExpression,
    InvalidIdentityRequest,
    InvalidPath,
    KeyNotAvailable,
    MetadataUnavailable,
)
from cloud_metadata.providers._spec import (
    API_VERSION_PLACEHOLDER,
    Auth,
    Document,
    Identity,
    ProviderSpec,
    is_valid_api_version,
)

logger = logging.getLogger(__name__)

HTTP_UNAUTHORIZED = 401
HTTP_NOT_FOUND = 404
HOP_LIMIT_STATUSES = (401, 403)

# Per provider name: the base URL that answered last, tried first next time.
_working_base_url: dict[str, str] = {}


# Per provider name: the session token, or None if the token flow failed and
# plain requests are used instead.
_tokens: dict[str, str | None] = {}


# Per (provider name, document name, API version): the parsed document.
_documents: dict[tuple[str, str, str | None], object] = {}

# Per provider name: why the token flow failed, if it did.
_token_errors: dict[str, MetadataUnavailable] = {}

HOP_LIMIT_HINT = (
    "the token request timed out and the plain request was rejected; if this "
    "runs in a container on AWS, the IMDS hop limit (HttpPutResponseHopLimit) "
    "may be too low, so raise it to 2 or allow IMDSv1"
)


def clear_cache() -> None:
    """Forget everything learned about providers in this process."""
    _working_base_url.clear()
    _tokens.clear()
    _token_errors.clear()
    _documents.clear()


def effective_api_version(spec: ProviderSpec, api_version: str | None) -> str | None:
    """Return the API version to use: the caller's, else the provider's default.

    Returns ``None`` for a provider that has no API versions.

    Raises:
        InvalidApiVersion: If the provider has no API versions and one is
            given, or the version has a character other than a letter, a
            digit, ``.``, ``_`` or ``-``.
    """
    if spec.api_version is None:
        if api_version is not None:
            msg = f"{spec.name}: the provider has no API versions"
            raise InvalidApiVersion(msg)
        return None
    if api_version is None:
        return spec.api_version.default
    if not is_valid_api_version(api_version):
        msg = (
            f"invalid API version {api_version!r}: use only letters, digits, "
            "'.', '_' and '-'"
        )
        raise InvalidApiVersion(msg)
    return api_version


def _fill_version(path: str, version: str | None) -> str:
    """Put the API version into a path that has the placeholder."""
    if version is None:
        return path
    return path.replace("{" + API_VERSION_PLACEHOLDER + "}", version)


def _is_timeout(err: BaseException | None) -> bool:
    while err is not None:
        if isinstance(err, TimeoutError):
            return True
        if isinstance(err, urllib.error.URLError) and isinstance(
            err.reason, TimeoutError
        ):
            return True
        err = err.__cause__
    return False


def _ordered_base_urls(spec: ProviderSpec) -> list[str]:
    urls = list(spec.base_urls)
    last = _working_base_url.get(spec.name)
    if last in urls:
        urls.remove(last)
        urls.insert(0, last)
    return urls


def _send(
    spec: ProviderSpec,
    method: str,
    path: str,
    headers: Mapping[str, str],
    timeout: float,
) -> _http.Response:
    """Send a request to the first base URL that answers.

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
                method, _http.join_url(base_url, path), headers, timeout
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


def _fetch_token(spec: ProviderSpec, auth: Auth, timeout: float) -> str | None:
    """Run the token flow. Returns None if no token could be obtained."""
    headers = {**spec.request_headers, **auth.request_headers}
    try:
        response = _send(spec, auth.method, auth.path, headers, timeout)
    except MetadataUnavailable as err:
        logger.warning("%s: token request failed (%s)", spec.name, err)
        _token_errors[spec.name] = err
        return None
    return response.body.strip() or None


def _session_token(spec: ProviderSpec, timeout: float) -> str | None:
    if spec.auth is None:
        return None
    if spec.name not in _tokens:
        _tokens[spec.name] = _fetch_token(spec, spec.auth, timeout)
    return _tokens[spec.name]


def _send_without_token(
    spec: ProviderSpec,
    method: str,
    path: str,
    headers: Mapping[str, str],
    timeout: float,
) -> _http.Response:
    """Send a plain request, explaining a likely AWS hop-limit failure."""
    try:
        return _send(spec, method, path, headers, timeout)
    except MetadataUnavailable as err:
        token_error = _token_errors.get(spec.name)
        if err.status in HOP_LIMIT_STATUSES and _is_timeout(token_error):
            msg = f"{spec.name}: {err}; {HOP_LIMIT_HINT}"
            raise MetadataUnavailable(msg, status=err.status) from err
        raise


def request(
    spec: ProviderSpec,
    path: str,
    *,
    method: str = "GET",
    timeout: float = _http.DEFAULT_TIMEOUT,
) -> _http.Response:
    """Send one request to the provider, applying its headers and token flow.

    If the provider has an ``auth`` flow, a token is requested first and sent
    in ``apply_header``. A token that the service rejects with ``401`` is
    replaced once. If no token can be obtained, the request is sent without
    one (for example AWS IMDSv1).

    Raises:
        MetadataUnavailable: If no base URL answers or the service returns an
            HTTP error.
    """
    token = _session_token(spec, timeout)
    headers = dict(spec.request_headers)
    if token is None or spec.auth is None:
        return _send_without_token(spec, method, path, headers, timeout)
    headers[spec.auth.apply_header] = token
    try:
        return _send(spec, method, path, headers, timeout)
    except MetadataUnavailable as err:
        if err.status != HTTP_UNAUTHORIZED:
            raise
    # The token expired or was revoked: get a new one and try once more.
    _tokens.pop(spec.name, None)
    token = _session_token(spec, timeout)
    if token is None:
        return _send_without_token(
            spec, method, path, dict(spec.request_headers), timeout
        )
    headers[spec.auth.apply_header] = token
    return _send(spec, method, path, headers, timeout)


def fetch_document(
    spec: ProviderSpec,
    name: str,
    *,
    timeout: float = _http.DEFAULT_TIMEOUT,
    api_version: str | None = None,
) -> object:
    """Fetch one named document, trying the provider's base URLs in order.

    Returns the parsed body for a ``json`` document and the stripped body for a
    ``text`` document.

    Raises:
        DocumentNotFound: If the spec has no document called ``name``.
        InvalidApiVersion: If ``api_version`` is not valid for the provider.
        MetadataUnavailable: If no base URL answers, the service returns an
            HTTP error or a JSON body is invalid.
    """
    document = spec.documents.get(name)
    if document is None:
        msg = f"unknown document {name!r}"
        raise DocumentNotFound(msg)
    version = effective_api_version(spec, api_version)
    path = _resolve_path(spec, document, timeout, version)
    response = request(spec, path, timeout=timeout)
    return _parse(spec, name, document, response.body)


def _resolve_path(
    spec: ProviderSpec, document: Document, timeout: float, version: str | None
) -> str:
    """Fill the placeholders of a document path from other documents."""
    # A value from the service must not be able to change the path, so it is
    # quoted. The version was checked, so it is not.
    values = {
        param: quote(
            str(get_document(spec, target, timeout=timeout, api_version=version)),
            safe=":",
        )
        for param, target in document.params.items()
    }
    return _fill_version(document.path, version).format(**values)


def _parse(spec: ProviderSpec, name: str, document: Document, body: str) -> object:
    if document.format == "text":
        return body.strip()
    try:
        return json.loads(body)
    except json.JSONDecodeError as err:
        msg = f"{spec.name}: document {name!r} is not valid JSON: {err}"
        raise MetadataUnavailable(msg) from err


def primary_document(spec: ProviderSpec) -> str:
    """Return the name of the spec's primary (first) document."""
    if not spec.documents:
        msg = f"{spec.name}: the provider defines no documents"
        raise ValueError(msg)
    return next(iter(spec.documents))


def get_document(
    spec: ProviderSpec,
    name: str,
    *,
    timeout: float = _http.DEFAULT_TIMEOUT,
    api_version: str | None = None,
) -> object:
    """Return a document, fetching it only the first time in this process.

    Each API version has its own cached copy.
    """
    cache_key = (spec.name, name, effective_api_version(spec, api_version))
    if cache_key not in _documents:
        _documents[cache_key] = fetch_document(
            spec, name, timeout=timeout, api_version=api_version
        )
    return _documents[cache_key]


def evaluate(
    spec: ProviderSpec,
    expression: str | None,
    document: str | None = None,
    *,
    timeout: float = _http.DEFAULT_TIMEOUT,
    api_version: str | None = None,
) -> object:
    """Evaluate a JMESPath expression against a document.

    ``document`` defaults to the primary document. An expression of ``None``
    returns the whole document. ``jmespath`` is imported only when an
    expression is evaluated.

    Raises:
        DocumentNotFound: If the spec has no document called ``document``.
        InvalidExpression: If the expression is not valid JMESPath.
        MetadataUnavailable: If the document cannot be fetched.
    """
    if document is None:
        document = primary_document(spec)
    data = get_document(spec, document, timeout=timeout, api_version=api_version)
    if expression is None:
        return data
    import jmespath  # noqa: PLC0415 - lazy, see DESIGN.md section 1
    import jmespath.exceptions  # noqa: PLC0415

    try:
        return jmespath.search(expression, data, options=functions.get_options())
    except jmespath.exceptions.JMESPathError as err:
        msg = f"invalid expression {expression!r}: {err}"
        raise InvalidExpression(msg) from err


def resolve(
    spec: ProviderSpec,
    key: str,
    *,
    timeout: float = _http.DEFAULT_TIMEOUT,
    api_version: str | None = None,
) -> str:
    """Return the value of a standard key as a string.

    Strings are returned as they are and other values as compact JSON.

    Raises:
        KeyNotAvailable: If the provider does not map the key, the value is
            empty, or the service has no such document (HTTP 404).
        MetadataUnavailable: If the service cannot be reached or fails.
    """
    if key not in spec.keys:
        msg = f"{spec.name}: key {key!r} is not available"
        raise KeyNotAvailable(msg)
    document, expression = spec.keys[key]
    try:
        value = evaluate(
            spec, expression, document, timeout=timeout, api_version=api_version
        )
    except MetadataUnavailable as err:
        if err.status == HTTP_NOT_FOUND:
            msg = f"{spec.name}: key {key!r} has no value on this instance"
            raise KeyNotAvailable(msg) from err
        raise
    if isinstance(value, str):
        value = value.strip()
    if value is None or value in ("", [], {}):
        msg = f"{spec.name}: key {key!r} has no value on this instance"
        raise KeyNotAvailable(msg)
    if isinstance(value, str):
        return value
    return json.dumps(value, separators=(",", ":"))


def _identity_query(
    name: str, identity: Identity, params: Mapping[str, str]
) -> list[tuple[str, str]]:
    """Check the caller's parameters and return the query pairs in order."""
    known = {param.name for param in identity.params}
    for given in params:
        if given not in known:
            msg = f"identity {name!r} has no parameter {given!r}"
            if known:
                msg += f" (available: {', '.join(sorted(known))})"
            raise InvalidIdentityRequest(msg)
    pairs = []
    for param in identity.params:
        value = params.get(param.name, param.default)
        if value is None:
            if param.required:
                msg = f"identity {name!r} needs the parameter {param.name!r}"
                raise InvalidIdentityRequest(msg)
            continue
        if not value:
            msg = f"identity {name!r}: parameter {param.name!r} must not be empty"
            raise InvalidIdentityRequest(msg)
        if param.choices and value not in param.choices:
            msg = (
                f"identity {name!r}: parameter {param.name!r} must be one of "
                f"{', '.join(param.choices)}, got {value!r}"
            )
            raise InvalidIdentityRequest(msg)
        pairs.append((param.name, value))
    return pairs


def fetch_identity(
    spec: ProviderSpec,
    name: str,
    params: Mapping[str, str] | None = None,
    *,
    timeout: float = _http.DEFAULT_TIMEOUT,
    api_version: str | None = None,
) -> str:
    """Request a proof of identity and return the stripped response body.

    The answer is never cached, because it depends on the parameters and on the
    time of the request. Parameter values are percent-encoded.

    Raises:
        KeyNotAvailable: If the provider has no identities, or the service
            has none for this instance (HTTP 404) or answers with nothing.
        InvalidIdentityRequest: If the name or a parameter is not valid.
        MetadataUnavailable: If the service cannot be reached or fails.
    """
    if not spec.identities:
        msg = f"{spec.name}: the provider does not offer an identity"
        raise KeyNotAvailable(msg)
    identity = spec.identities.get(name)
    if identity is None:
        msg = (
            f"{spec.name}: unknown identity {name!r} "
            f"(available: {', '.join(spec.identities)})"
        )
        raise InvalidIdentityRequest(msg)
    pairs = _identity_query(name, identity, params or {})
    path = _fill_version(identity.path, effective_api_version(spec, api_version))
    if pairs:
        separator = "&" if "?" in path else "?"
        path += separator + urlencode(pairs, quote_via=quote)
    try:
        body = request(spec, path, timeout=timeout).body.strip()
    except MetadataUnavailable as err:
        if err.status == HTTP_NOT_FOUND:
            msg = f"{spec.name}: identity {name!r} is not available on this instance"
            raise KeyNotAvailable(msg) from err
        raise
    if not body:
        msg = f"{spec.name}: identity {name!r} returned nothing"
        raise KeyNotAvailable(msg)
    return body


def api_versions(
    spec: ProviderSpec, *, timeout: float = _http.DEFAULT_TIMEOUT
) -> tuple[str, ...]:
    """Return the API versions that the service lists, in its order.

    Raises:
        KeyNotAvailable: If the provider has no API versions, or the service
            has no listing (HTTP 404).
        MetadataUnavailable: If the service cannot be reached, fails or sends a
            list that cannot be read.
    """
    api = spec.api_version
    if api is None:
        msg = f"{spec.name}: the provider has no API versions"
        raise KeyNotAvailable(msg)
    listing = api.versions
    try:
        body = request(spec, listing.path, timeout=timeout).body
    except MetadataUnavailable as err:
        if err.status == HTTP_NOT_FOUND:
            msg = f"{spec.name}: the service lists no API versions (HTTP 404)"
            raise KeyNotAvailable(msg) from err
        raise
    if listing.format == "lines":
        lines = (line.strip().rstrip("/") for line in body.splitlines())
        return tuple(line for line in lines if line)
    data = _parse(spec, "api versions", Document(listing.path, "json"), body)
    found = data.get(listing.field) if isinstance(data, dict) else None
    if not isinstance(found, list) or not all(isinstance(v, str) for v in found):
        msg = f"{spec.name}: the API version list has no {listing.field!r} list"
        raise MetadataUnavailable(msg)
    return tuple(found)


def _check_path(path: str) -> None:
    """Accept only a path that cannot break the request line."""
    printable = all(0x21 <= ord(char) <= 0x7E for char in path)  # noqa: PLR2004
    if not path.startswith("/") or not printable:
        msg = (
            "the path must start with '/' and have only printable ASCII "
            f"characters and no spaces, got {path!r}"
        )
        raise InvalidPath(msg)


def fetch(
    spec: ProviderSpec, path: str, *, timeout: float = _http.DEFAULT_TIMEOUT
) -> str:
    """Request one path of the metadata service and return the stripped body.

    The path is sent as it is, after the base URL, with the provider's headers
    and token flow. It can have a query string. The answer is never cached and
    can be empty.

    Raises:
        InvalidPath: If the path does not start with ``/`` or has a character
            that is not printable ASCII, or a space.
        KeyNotAvailable: If the service has nothing at the path (HTTP 404).
        MetadataUnavailable: If the service cannot be reached or fails.
    """
    _check_path(path)
    try:
        return request(spec, path, timeout=timeout).body.strip()
    except MetadataUnavailable as err:
        if err.status == HTTP_NOT_FOUND:
            msg = f"{spec.name}: nothing at {path!r} (HTTP 404)"
            raise KeyNotAvailable(msg) from err
        raise


# A provider change can alter every cached value.
registry.add_change_callback(clear_cache)
