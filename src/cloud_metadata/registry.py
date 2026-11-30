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

"""The ordered registry of cloud providers.

Built-in providers are registered at import time in a fixed order. Providers
registered later follow in registration order.
"""

from collections.abc import Callable

from cloud_metadata.errors import ProviderNotDetected
from cloud_metadata.providers._spec import ProviderSpec

__all__ = [
    "ProviderSpec",
    "add_change_callback",
    "get_spec",
    "names",
    "register",
    "specs",
    "unregister",
]

# Insertion ordered: built-in providers first, then runtime registrations.
_registry: dict[str, ProviderSpec] = {}
_callbacks: list[Callable[[], None]] = []


def add_change_callback(callback: Callable[[], None]) -> None:
    """Call ``callback`` whenever a provider is registered or removed.

    Modules that cache provider data use this to drop their caches without the
    registry importing them.
    """
    if callback not in _callbacks:
        _callbacks.append(callback)


def _notify() -> None:
    for callback in _callbacks:
        callback()


def register(spec: ProviderSpec, replace: bool = False) -> None:
    """Add a provider.

    A replaced provider keeps its position in the registry.

    Raises:
        TypeError: If ``spec`` is not a ``ProviderSpec``.
        ValueError: If the name is already registered and ``replace`` is false.
    """
    if not isinstance(spec, ProviderSpec):
        msg = f"spec: expected ProviderSpec, got {type(spec).__name__}"
        raise TypeError(msg)
    if spec.name in _registry and not replace:
        msg = f"name: provider {spec.name!r} is already registered"
        raise ValueError(msg)
    _registry[spec.name] = spec
    _notify()


def unregister(name: str) -> None:
    """Remove a provider.

    Raises:
        ProviderNotDetected: If no provider has that name.
    """
    if name not in _registry:
        msg = f"unknown provider {name!r}"
        raise ProviderNotDetected(msg)
    del _registry[name]
    _notify()


def names() -> tuple[str, ...]:
    """Return the registered provider names in registry order."""
    return tuple(_registry)


def specs() -> tuple[ProviderSpec, ...]:
    """Return the registered provider specs in registry order."""
    return tuple(_registry.values())


def get_spec(name: str) -> ProviderSpec:
    """Return the spec registered under ``name``.

    Raises:
        ProviderNotDetected: If no provider has that name.
    """
    try:
        return _registry[name]
    except KeyError:
        known = ", ".join(_registry) or "none"
        msg = f"unknown provider {name!r} (registered: {known})"
        raise ProviderNotDetected(msg) from None


def _register_builtins() -> None:
    """Register the built-in providers in their fixed order."""
    from cloud_metadata.providers import (  # noqa: PLC0415
        alibaba,
        amazon,
        google,
        microsoft,
        oracle,
    )

    for module in (amazon, microsoft, google, oracle, alibaba):
        register(module.SPEC)


_register_builtins()
