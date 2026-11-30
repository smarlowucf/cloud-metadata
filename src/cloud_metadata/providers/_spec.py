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

"""Data types that describe a cloud provider."""

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Literal


@dataclass(frozen=True)
class Probe:
    """A path that confirms a provider during detection.

    The path is resolved against each of the provider's base URLs and sent with
    the same headers and token flow as a normal request.
    """

    path: str


@dataclass(frozen=True)
class Auth:
    """A token flow: request a token, then send it on later requests."""

    method: str
    path: str
    apply_header: str
    request_headers: Mapping[str, str] = field(default_factory=dict)


@dataclass(frozen=True)
class Document:
    """A named metadata document: its path and body format."""

    path: str
    format: Literal["json", "text"]


@dataclass(frozen=True)
class ProviderSpec:
    """Everything the engine and detection need to know about one provider."""

    name: str
    dmi_match: tuple[str, ...] = ()
    probes: tuple[Probe, ...] = ()
    base_urls: tuple[str, ...] = ()
    request_headers: Mapping[str, str] = field(default_factory=dict)
    auth: Auth | None = None
    documents: Mapping[str, Document] = field(default_factory=dict)
    keys: Mapping[str, tuple[str, str | None]] = field(default_factory=dict)
