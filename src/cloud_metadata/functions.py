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

"""Custom JMESPath functions.

JMESPath has no string splitting, so a few cloud responses (for example Google
machine types and zones, which are full resource paths) need small helpers.
Google also reports one IPv6 list for both internal and external addresses, so
there are helpers that pick the private or the public one. Alibaba does not say
which kind its IPv6 addresses are, so ``first_ipv6`` takes the first of any kind.
Azure has no single ID for a Marketplace image, so ``image_urn`` builds the
``publisher:offer:sku:version`` URN from the image reference.
These are the only non-data extension point for provider expressions.

``jmespath`` is imported only when :func:`get_options` is first called, so
importing this module is cheap.
"""

import ipaddress
import re
from functools import cache
from typing import TYPE_CHECKING, NotRequired, TypedDict

if TYPE_CHECKING:
    import jmespath


class _Signature(TypedDict):
    """An argument signature, as ``jmespath.functions.signature`` takes it."""

    types: list[str]
    variadic: NotRequired[bool]


_ZONE_SUFFIX = re.compile(r"-[a-z]$")

# Unique local addresses (private) and global unicast addresses (public).
_IPV6_PRIVATE = ipaddress.IPv6Network("fc00::/7")
_IPV6_PUBLIC = ipaddress.IPv6Network("2000::/3")


def basename(path: str | None) -> str | None:
    """Return the last ``/`` separated segment of ``path``.

    A trailing ``/`` is ignored. ``None`` stays ``None``.
    """
    if path is None:
        return None
    return path.rstrip("/").rsplit("/", 1)[-1]


def strip_zone_suffix(zone: str | None) -> str | None:
    """Remove the trailing zone letter, for example ``us-central1-a``.

    Returns ``us-central1``. A value without a zone letter is returned
    unchanged. ``None`` stays ``None``.
    """
    if zone is None:
        return None
    return _ZONE_SUFFIX.sub("", zone)


_SEPARATORS = re.compile(r"""[\s,\[\]"']+""")


def _ipv6_addresses(value: object) -> list[str]:
    """Return every IPv6 address in ``value``, without prefix lengths.

    ``value`` is an address, a range such as ``fd20:1::/96``, a list of those, or
    text that holds them with brackets, quotes or commas around them, for
    example ``["2408::1", "2408::2"]``. Anything that is not an IPv6 address is
    skipped.
    """
    if isinstance(value, list):
        return [address for entry in value for address in _ipv6_addresses(entry)]
    if not isinstance(value, str):
        return []
    addresses = []
    for token in _SEPARATORS.split(value):
        if not token:
            continue
        text = token.split("/", 1)[0]
        try:
            ipaddress.IPv6Address(text)
        except ValueError:
            continue
        addresses.append(text)
    return addresses


def _first_ipv6_in(value: object, network: ipaddress.IPv6Network) -> str | None:
    for text in _ipv6_addresses(value):
        if ipaddress.IPv6Address(text) in network:
            return text
    return None


def first_ipv6(value: str | list[object] | None) -> str | None:
    """Return the first IPv6 address in ``value``, whatever its scope.

    Brackets, quotes, commas and prefix lengths are ignored, so this reads a
    bare ``[2408::1]`` as well as a JSON list. Returns ``None`` if there is no
    IPv6 address.
    """
    addresses = _ipv6_addresses(value)
    return addresses[0] if addresses else None


def ipv6_private(value: str | list[object] | None) -> str | None:
    """Return the first private (unique local, ``fc00::/7``) IPv6 address.

    ``value`` is an address or range, or a list of them. A prefix length is
    dropped. Returns ``None`` if there is no such address.
    """
    return _first_ipv6_in(value, _IPV6_PRIVATE)


def ipv6_public(value: str | list[object] | None) -> str | None:
    """Return the first public (global unicast, ``2000::/3``) IPv6 address.

    ``value`` is an address or range, or a list of them. A prefix length is
    dropped. Returns ``None`` if there is no such address.
    """
    return _first_ipv6_in(value, _IPV6_PUBLIC)


def image_urn(reference: dict[str, object] | None) -> str | None:
    """Return the ``publisher:offer:sku:version`` URN of a Marketplace image.

    ``reference`` is the ``imageReference`` object of an Azure instance. The
    version is ``exactVersion`` when that is set, otherwise ``version``, which
    may be ``latest``. The values are used as they are, apart from stripping
    white space. Returns ``None`` if the reference is missing or any part is
    absent, empty or not a string, so a custom image does not get a URN like
    ``:::``.
    """
    if reference is None:
        return None
    parts = []
    for fields in (
        ("publisher",),
        ("offer",),
        ("sku",),
        ("exactVersion", "version"),
    ):
        text = next(
            (
                value.strip()
                for field in fields
                if isinstance(value := reference.get(field), str) and value.strip()
            ),
            None,
        )
        if text is None:
            return None
        parts.append(text)
    return ":".join(parts)


@cache
def get_options() -> "jmespath.Options":
    """Return JMESPath options with the custom functions registered."""
    import jmespath  # noqa: PLC0415 - lazy, see module docstring
    import jmespath.functions  # noqa: PLC0415

    string_or_null: _Signature = {"types": ["string", "null"]}
    address_list: _Signature = {"types": ["array", "string", "null"]}
    object_or_null: _Signature = {"types": ["object", "null"]}

    class CloudMetadataFunctions(jmespath.functions.Functions):
        @jmespath.functions.signature(string_or_null)
        def _func_basename(self, path: str | None) -> str | None:
            return basename(path)

        @jmespath.functions.signature(string_or_null)
        def _func_strip_zone_suffix(self, zone: str | None) -> str | None:
            return strip_zone_suffix(zone)

        @jmespath.functions.signature(address_list)
        def _func_first_ipv6(self, value: str | list[object] | None) -> str | None:
            return first_ipv6(value)

        @jmespath.functions.signature(address_list)
        def _func_ipv6_private(self, value: str | list[object] | None) -> str | None:
            return ipv6_private(value)

        @jmespath.functions.signature(address_list)
        def _func_ipv6_public(self, value: str | list[object] | None) -> str | None:
            return ipv6_public(value)

        @jmespath.functions.signature(object_or_null)
        def _func_image_urn(self, reference: dict[str, object] | None) -> str | None:
            return image_urn(reference)

    return jmespath.Options(custom_functions=CloudMetadataFunctions())
