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

"""One metadata command and API for every public cloud.

Example:
    >>> import cloud_metadata as cm
    >>> cm.detect_provider()  # doctest: +SKIP
    'amazon'
    >>> cm.get("instance-id")  # doctest: +SKIP
    'i-0123456789abcdef0'
"""

from collections.abc import Mapping

from cloud_metadata import _http, detect, engine, registry
from cloud_metadata.errors import (
    CloudMetadataError,
    DocumentNotFound,
    InvalidApiVersion,
    InvalidExpression,
    InvalidIdentityRequest,
    InvalidPath,
    KeyNotAvailable,
    MetadataUnavailable,
    ProviderNotDetected,
)
from cloud_metadata.providers._spec import (
    STANDARD_KEYS,
    ApiVersion,
    Auth,
    Document,
    Identity,
    IdentityParam,
    Probe,
    ProviderSpec,
    VersionList,
)
from cloud_metadata.registry import register, unregister

__version__ = "1.4.0"

__all__ = [
    "STANDARD_KEYS",
    "ApiVersion",
    "Auth",
    "CloudMetadataError",
    "Document",
    "DocumentNotFound",
    "Identity",
    "IdentityParam",
    "InvalidApiVersion",
    "InvalidExpression",
    "InvalidIdentityRequest",
    "InvalidPath",
    "KeyNotAvailable",
    "MetadataUnavailable",
    "Probe",
    "ProviderNotDetected",
    "ProviderSpec",
    "VersionList",
    "api_versions",
    "clear_cache",
    "detect_provider",
    "fetch",
    "get",
    "identities",
    "identity",
    "keys",
    "providers",
    "query",
    "raw",
    "register",
    "unregister",
]


def _timeout(timeout: float | None) -> float:
    return _http.DEFAULT_TIMEOUT if timeout is None else timeout


def _spec(provider: str | None, timeout: float | None) -> ProviderSpec:
    """Return the named provider, or the detected one if ``provider`` is None."""
    if provider is None:
        provider = detect.detect_provider(timeout=_timeout(timeout))
    return registry.get_spec(provider)


def detect_provider(*, timeout: float | None = None) -> str:
    """Return the name of the cloud provider this process runs on.

    Raises:
        ProviderNotDetected: If no registered provider matches.
    """
    return detect.detect_provider(timeout=_timeout(timeout))


def get(
    key: str,
    *,
    provider: str | None = None,
    timeout: float | None = None,
    api_version: str | None = None,
) -> str:
    """Return the value of a standard key, for example ``"private-ipv4"``.

    Args:
        key: One of :data:`STANDARD_KEYS`.
        provider: Provider name. Detected automatically if ``None``.
        timeout: Seconds to wait for each request. Defaults to 2.
        api_version: API version of the metadata service. Defaults to the
            provider's own default, see :func:`api_versions`.

    Raises:
        ProviderNotDetected: If the provider is unknown or not detected.
        InvalidApiVersion: If the provider has no API versions or the version
            is not valid. It is also a ``ValueError``.
        KeyNotAvailable: If the provider has no value for the key.
        MetadataUnavailable: If the metadata service cannot be reached.
    """
    spec = _spec(provider, timeout)
    return engine.resolve(spec, key, timeout=_timeout(timeout), api_version=api_version)


def query(
    expression: str,
    *,
    document: str | None = None,
    provider: str | None = None,
    timeout: float | None = None,
    api_version: str | None = None,
) -> object:
    """Evaluate a JMESPath expression against one of the provider's documents.

    The document defaults to the provider's primary (first) document. The
    helpers ``basename`` and ``strip_zone_suffix`` are available.

    Raises:
        ProviderNotDetected: If the provider is unknown or not detected.
        DocumentNotFound: If the provider has no document with that name. It is
            also a ``KeyError``.
        InvalidExpression: If the expression is not valid JMESPath. It is also
            a ``ValueError``.
        MetadataUnavailable: If the metadata service cannot be reached.
    """
    spec = _spec(provider, timeout)
    return engine.evaluate(
        spec, expression, document, timeout=_timeout(timeout), api_version=api_version
    )


def raw(
    *,
    document: str | None = None,
    provider: str | None = None,
    timeout: float | None = None,
    api_version: str | None = None,
) -> object:
    """Return one of the provider's documents as the provider sends it.

    A JSON document is returned parsed and a text document as a string. The
    document defaults to the provider's primary (first) document.
    """
    spec = _spec(provider, timeout)
    return engine.evaluate(
        spec, None, document, timeout=_timeout(timeout), api_version=api_version
    )


def fetch(
    path: str, *, provider: str | None = None, timeout: float | None = None
) -> str:
    """Request one path of the metadata service and return the answer.

    This is for entries that no standard key or document covers, for example
    ``fetch("/computeMetadata/v1/instance/disks/")`` on Google Compute Engine.
    The path comes after the base URL, so it includes the version prefix, and
    can have a query string. The provider's headers and token flow are applied.
    The answer is stripped and never cached, and it can be empty.

    Args:
        path: Absolute path on the metadata service, starting with ``/``.
        provider: Provider name. Detected automatically if ``None``.
        timeout: Seconds to wait for each request. Defaults to 2.

    Raises:
        ProviderNotDetected: If the provider is unknown or not detected.
        InvalidPath: If the path is not valid. It is also a ``ValueError``.
        KeyNotAvailable: If the service has nothing at the path (HTTP 404).
        MetadataUnavailable: If the metadata service cannot be reached.
    """
    spec = _spec(provider, timeout)
    return engine.fetch(spec, path, timeout=_timeout(timeout))


def identity(
    name: str | None = None,
    *,
    params: Mapping[str, str] | None = None,
    provider: str | None = None,
    timeout: float | None = None,
    api_version: str | None = None,
) -> str:
    """Request a signed proof of identity, such as a token, from the provider.

    The name defaults to the provider's first identity, see :func:`identities`.
    The answer is never cached. For example, on Google Compute Engine
    ``identity(params={"audience": "https://example.com"})`` returns a JWT.

    Args:
        name: The identity to request. Defaults to the first one.
        params: Query parameters for the request. Which ones exist depends on
            the identity.
        provider: Provider name. Detected automatically if ``None``.
        timeout: Seconds to wait for each request. Defaults to 2.
        api_version: API version of the metadata service. Defaults to the
            provider's own default.

    Raises:
        ProviderNotDetected: If the provider is unknown or not detected.
        InvalidApiVersion: If the provider has no API versions or the version
            is not valid. It is also a ``ValueError``.
        InvalidIdentityRequest: If the name or a parameter is not valid. It is
            also a ``ValueError``.
        KeyNotAvailable: If the provider or the instance has no such identity.
        MetadataUnavailable: If the metadata service cannot be reached.
    """
    spec = _spec(provider, timeout)
    if name is None:
        if not spec.identities:
            msg = f"{spec.name}: the provider does not offer an identity"
            raise KeyNotAvailable(msg)
        name = next(iter(spec.identities))
    return engine.fetch_identity(
        spec, name, params, timeout=_timeout(timeout), api_version=api_version
    )


def api_versions(
    *, provider: str | None = None, timeout: float | None = None
) -> tuple[str, ...]:
    """Return the API versions that the metadata service lists.

    The service is asked, so the list is what this instance supports. Some
    services leave out their newest versions. Pass one of them as
    ``api_version`` to the other functions.

    Raises:
        ProviderNotDetected: If the provider is unknown or not detected.
        KeyNotAvailable: If the provider has no API versions.
        MetadataUnavailable: If the metadata service cannot be reached.
    """
    spec = _spec(provider, timeout)
    return engine.api_versions(spec, timeout=_timeout(timeout))


def identities(
    *, provider: str | None = None, timeout: float | None = None
) -> tuple[str, ...]:
    """Return the names of the identities the provider offers.

    The first one is the default of :func:`identity`. This does not contact the
    metadata service when ``provider`` is given.
    """
    return tuple(_spec(provider, timeout).identities)


def keys(
    *, provider: str | None = None, timeout: float | None = None
) -> tuple[str, ...]:
    """Return the standard keys the provider supports.

    Standard keys come first, in :data:`STANDARD_KEYS` order, followed by any
    other keys the provider defines, sorted by name. This does not contact the metadata
    service when ``provider`` is given.
    """
    mapped = _spec(provider, timeout).keys
    standard = tuple(key for key in STANDARD_KEYS if key in mapped)
    return standard + tuple(sorted(key for key in mapped if key not in STANDARD_KEYS))


def clear_cache() -> None:
    """Forget the cached documents, tokens and the detected provider.

    The next call contacts the metadata service again. Providers that are
    registered or removed clear the caches on their own.
    """
    engine.clear_cache()
    detect.clear_cache()


def providers() -> tuple[str, ...]:
    """Return the names of the registered providers, in registry order."""
    return registry.names()
