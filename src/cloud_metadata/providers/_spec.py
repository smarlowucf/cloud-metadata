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
from string import Formatter
from typing import Literal
from urllib.parse import urlsplit

STANDARD_KEYS = (
    "instance-id",
    "instance-type",
    "region",
    "zone",
    "private-ipv4",
    "private-ipv6",
    "public-ipv4",
    "public-ipv6",
    "hostname",
    "image-id",
)
DOCUMENT_FORMATS = ("json", "text")
AUTH_METHODS = ("GET", "POST", "PUT")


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
    """A named metadata document: its path and body format.

    A path can contain placeholders such as ``{mac}``. ``params`` maps each
    placeholder to the name of a ``text`` document whose body is put in its
    place, so a path that depends on another value (for example a MAC address)
    stays data.
    """

    path: str
    format: Literal["json", "text"]
    params: Mapping[str, str] = field(default_factory=dict)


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

    def __post_init__(self) -> None:
        """Validate the spec. Errors are ``ValueError`` naming the bad field."""
        self._check_name()
        self._check_base_urls()
        self._check_probes()
        self._check_auth()
        self._check_documents()
        self._check_keys()

    def _check_name(self) -> None:
        if not isinstance(self.name, str) or not self.name.strip():
            msg = "name: must be a non-empty string"
            raise ValueError(msg)

    def _check_base_urls(self) -> None:
        for index, url in enumerate(self.base_urls):
            parts = urlsplit(url)
            if parts.scheme != "http" or not parts.netloc:
                msg = f"base_urls[{index}]: must be an http URL, got {url!r}"
                raise ValueError(msg)

    def _check_probes(self) -> None:
        for index, probe in enumerate(self.probes):
            _check_path(f"probes[{index}].path", probe.path)

    def _check_auth(self) -> None:
        auth = self.auth
        if auth is None:
            return
        if auth.method not in AUTH_METHODS:
            msg = f"auth.method: must be one of {AUTH_METHODS}, got {auth.method!r}"
            raise ValueError(msg)
        _check_path("auth.path", auth.path)
        if not auth.apply_header or not auth.apply_header.strip():
            msg = "auth.apply_header: must be a non-empty header name"
            raise ValueError(msg)

    def _check_documents(self) -> None:
        for name, document in self.documents.items():
            if document.format not in DOCUMENT_FORMATS:
                msg = (
                    f"documents[{name!r}].format: must be one of "
                    f"{DOCUMENT_FORMATS}, got {document.format!r}"
                )
                raise ValueError(msg)
            _check_path(f"documents[{name!r}].path", document.path)
            self._check_params(name, document)
        self._check_param_cycles()

    def _check_params(self, name: str, document: Document) -> None:
        placeholders = {
            field_name
            for _, field_name, _, _ in Formatter().parse(document.path)
            if field_name is not None
        }
        declared = set(document.params)
        if placeholders != declared:
            msg = (
                f"documents[{name!r}].params: placeholders {sorted(placeholders)} "
                f"in the path do not match params {sorted(declared)}"
            )
            raise ValueError(msg)
        for param, target in document.params.items():
            where = f"documents[{name!r}].params[{param!r}]"
            referenced = self.documents.get(target)
            if referenced is None:
                msg = f"{where}: unknown document {target!r}"
                raise ValueError(msg)
            if referenced.format != "text":
                msg = f"{where}: document {target!r} must be a text document"
                raise ValueError(msg)

    def _check_param_cycles(self) -> None:
        for start in self.documents:
            seen: set[str] = set()
            pending = [start]
            while pending:
                current = pending.pop()
                for target in self.documents[current].params.values():
                    if target == start:
                        msg = f"documents[{start!r}].params: depends on itself"
                        raise ValueError(msg)
                    if target not in seen:
                        seen.add(target)
                        pending.append(target)

    def _check_keys(self) -> None:
        for key, (name, expression) in self.keys.items():
            document = self.documents.get(name)
            if document is None:
                msg = f"keys[{key!r}]: unknown document {name!r}"
                raise ValueError(msg)
            if document.format == "text" and expression is not None:
                msg = (
                    f"keys[{key!r}]: text document {name!r} cannot have an "
                    f"expression, got {expression!r}"
                )
                raise ValueError(msg)


def _check_path(field_name: str, path: str) -> None:
    if not isinstance(path, str) or not path.startswith("/"):
        msg = f"{field_name}: must start with '/', got {path!r}"
        raise ValueError(msg)
