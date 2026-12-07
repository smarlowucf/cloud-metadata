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

"""Load the built-in provider specs from their JSON data files.

The files live in the ``data`` directory next to this module, so other
implementations of the tool can read the same provider tables. ``index.json``
lists the providers in registry order, which is also the detection order. Each
provider has one ``<name>.json`` file.

Provider file layout (every field except ``name`` is optional)::

    {
      "name": "amazon",
      "notes": ["Free text for readers. The loader ignores it."],
      "dmi_match": ["amazon", "ec2"],
      "probes": [{"path": "/latest/meta-data/"}],
      "base_urls": ["http://169.254.169.254"],
      "request_headers": {"Name": "value"},
      "auth": {
        "method": "PUT",
        "path": "/latest/api/token",
        "apply_header": "X-token",
        "request_headers": {"Name": "value"}
      },
      "documents": [
        {"name": "ipv6s", "path": "/x/{mac}", "format": "text",
         "params": {"mac": "mac"}}
      ],
      "keys": {"instance-id": {"document": "identity", "expression": "id"}},
      "api_version": {
        "default": "v1",
        "versions": {"path": "/versions", "format": "lines"}
      },
      "identities": [
        {"name": "token", "path": "/id?v=1",
         "params": [{"name": "audience", "required": true},
                    {"name": "format", "default": "full",
                     "choices": ["full", "standard"]}]}
      ]
    }

``documents`` is a list, not an object, because the first document is the
primary one and a list keeps its order in every language. ``expression`` is
left out for a key that returns the whole document. An identity is a signed
proof such as a token. It is never cached, and its ``params`` are query
parameters that the caller can pass. ``api_version`` says which version a path
uses when it contains ``{api_version}``, and where the versions are listed
(``"format": "json"`` also needs ``"field"``, the key of the list).
"""

import json
from importlib import resources
from importlib.resources.abc import Traversable
from typing import TYPE_CHECKING, Any, cast

from cloud_metadata.providers._spec import (
    ApiVersion,
    Auth,
    Document,
    Identity,
    IdentityParam,
    Probe,
    ProviderSpec,
    VersionList,
)

if TYPE_CHECKING:
    from typing import Literal

_INDEX = "index.json"


def _fields(
    value: object, where: str, *, required: tuple[str, ...], optional: tuple[str, ...]
) -> dict[str, Any]:
    """Check that ``value`` is an object with only the allowed fields."""
    if not isinstance(value, dict):
        msg = f"{where}: must be an object, got {type(value).__name__}"
        raise ValueError(msg)
    for name in required:
        if name not in value:
            msg = f"{where}: missing field {name!r}"
            raise ValueError(msg)
    unknown = sorted(set(value) - set(required) - set(optional))
    if unknown:
        msg = f"{where}: unknown field {unknown[0]!r}"
        raise ValueError(msg)
    return value


def _list(value: object, where: str) -> list[Any]:
    if not isinstance(value, list):
        msg = f"{where}: must be a list, got {type(value).__name__}"
        raise ValueError(msg)
    return value


def _string(value: object, where: str) -> str:
    if not isinstance(value, str):
        msg = f"{where}: must be a string, got {type(value).__name__}"
        raise ValueError(msg)
    return value


def _strings(value: object, where: str) -> tuple[str, ...]:
    items = _list(value, where)
    return tuple(_string(item, f"{where}[{i}]") for i, item in enumerate(items))


def _string_map(value: object, where: str) -> dict[str, str]:
    if not isinstance(value, dict):
        msg = f"{where}: must be an object, got {type(value).__name__}"
        raise ValueError(msg)
    return {
        _string(name, where): _string(item, f"{where}[{name!r}]")
        for name, item in value.items()
    }


def _probes(value: object, where: str) -> tuple[Probe, ...]:
    probes = []
    for index, item in enumerate(_list(value, where)):
        here = f"{where}[{index}]"
        data = _fields(item, here, required=("path",), optional=())
        probes.append(Probe(_string(data["path"], f"{here}.path")))
    return tuple(probes)


def _auth(value: object, where: str) -> Auth:
    data = _fields(
        value,
        where,
        required=("method", "path", "apply_header"),
        optional=("request_headers",),
    )
    return Auth(
        method=_string(data["method"], f"{where}.method"),
        path=_string(data["path"], f"{where}.path"),
        apply_header=_string(data["apply_header"], f"{where}.apply_header"),
        request_headers=_string_map(
            data.get("request_headers", {}), f"{where}.request_headers"
        ),
    )


def _documents(value: object, where: str) -> dict[str, Document]:
    documents: dict[str, Document] = {}
    for index, item in enumerate(_list(value, where)):
        here = f"{where}[{index}]"
        data = _fields(
            item,
            here,
            required=("name", "path", "format"),
            optional=("params",),
        )
        name = _string(data["name"], f"{here}.name")
        if name in documents:
            msg = f"{here}.name: duplicate document {name!r}"
            raise ValueError(msg)
        documents[name] = Document(
            path=_string(data["path"], f"{here}.path"),
            # Not checked here: ProviderSpec validates the format when it is built.
            format=cast(
                "Literal['json', 'text']", _string(data["format"], f"{here}.format")
            ),
            params=_string_map(data.get("params", {}), f"{here}.params"),
        )
    return documents


def _keys(value: object, where: str) -> dict[str, tuple[str, str | None]]:
    if not isinstance(value, dict):
        msg = f"{where}: must be an object, got {type(value).__name__}"
        raise ValueError(msg)
    keys: dict[str, tuple[str, str | None]] = {}
    for key, item in value.items():
        here = f"{where}[{key!r}]"
        data = _fields(item, here, required=("document",), optional=("expression",))
        expression = data.get("expression")
        if expression is not None:
            expression = _string(expression, f"{here}.expression")
        keys[key] = (_string(data["document"], f"{here}.document"), expression)
    return keys


def _identity_params(value: object, where: str) -> tuple[IdentityParam, ...]:
    params = []
    for index, item in enumerate(_list(value, where)):
        here = f"{where}[{index}]"
        data = _fields(
            item,
            here,
            required=("name",),
            optional=("required", "default", "choices"),
        )
        required = data.get("required", False)
        if not isinstance(required, bool):
            msg = f"{here}.required: must be a boolean, got {type(required).__name__}"
            raise ValueError(msg)
        default = data.get("default")
        if default is not None:
            default = _string(default, f"{here}.default")
        params.append(
            IdentityParam(
                name=_string(data["name"], f"{here}.name"),
                required=required,
                default=default,
                choices=_strings(data.get("choices", []), f"{here}.choices"),
            )
        )
    return tuple(params)


def _identities(value: object, where: str) -> dict[str, Identity]:
    identities: dict[str, Identity] = {}
    for index, item in enumerate(_list(value, where)):
        here = f"{where}[{index}]"
        data = _fields(item, here, required=("name", "path"), optional=("params",))
        name = _string(data["name"], f"{here}.name")
        if name in identities:
            msg = f"{here}.name: duplicate identity {name!r}"
            raise ValueError(msg)
        identities[name] = Identity(
            path=_string(data["path"], f"{here}.path"),
            params=_identity_params(data.get("params", []), f"{here}.params"),
        )
    return identities


def _api_version(value: object, where: str) -> ApiVersion:
    data = _fields(value, where, required=("default", "versions"), optional=())
    listing = _fields(
        data["versions"],
        f"{where}.versions",
        required=("path",),
        optional=("format", "field"),
    )
    field = listing.get("field")
    if field is not None:
        field = _string(field, f"{where}.versions.field")
    return ApiVersion(
        default=_string(data["default"], f"{where}.default"),
        versions=VersionList(
            path=_string(listing["path"], f"{where}.versions.path"),
            # Not checked here: ProviderSpec validates the format.
            format=cast(
                "Literal['lines', 'json']",
                _string(listing.get("format", "lines"), f"{where}.versions.format"),
            ),
            field=field,
        ),
    )


def spec_from_dict(data: object, source: str) -> ProviderSpec:
    """Build a validated ``ProviderSpec`` from decoded provider JSON.

    Args:
        data: The decoded JSON value of one provider file.
        source: The file name, used to prefix error messages.

    Raises:
        ValueError: If a field is missing, unknown or of the wrong type, or if
            ``ProviderSpec`` rejects the result. The message names ``source``
            and the field.
    """
    fields = _fields(
        data,
        source,
        required=("name",),
        optional=(
            "notes",
            "dmi_match",
            "probes",
            "base_urls",
            "request_headers",
            "auth",
            "documents",
            "keys",
            "identities",
            "api_version",
        ),
    )
    if "notes" in fields:
        _strings(fields["notes"], f"{source}: notes")
    auth = fields.get("auth")
    api_version = fields.get("api_version")
    parts: dict[str, Any] = {
        "name": _string(fields["name"], f"{source}: name"),
        "dmi_match": _strings(fields.get("dmi_match", []), f"{source}: dmi_match"),
        "probes": _probes(fields.get("probes", []), f"{source}: probes"),
        "base_urls": _strings(fields.get("base_urls", []), f"{source}: base_urls"),
        "request_headers": _string_map(
            fields.get("request_headers", {}), f"{source}: request_headers"
        ),
        "auth": None if auth is None else _auth(auth, f"{source}: auth"),
        "documents": _documents(fields.get("documents", []), f"{source}: documents"),
        "keys": _keys(fields.get("keys", {}), f"{source}: keys"),
        "identities": _identities(
            fields.get("identities", []), f"{source}: identities"
        ),
        "api_version": (
            None
            if api_version is None
            else _api_version(api_version, f"{source}: api_version")
        ),
    }
    try:
        return ProviderSpec(**parts)
    except ValueError as err:
        msg = f"{source}: {err}"
        raise ValueError(msg) from err


def _read_json(directory: Traversable, name: str) -> object:
    try:
        return json.loads((directory / name).read_text(encoding="utf-8"))
    except FileNotFoundError:
        msg = f"{name}: file not found in the provider data directory"
        raise ValueError(msg) from None
    except json.JSONDecodeError as err:
        msg = f"{name}: invalid JSON: {err}"
        raise ValueError(msg) from err


def load_builtins() -> tuple[ProviderSpec, ...]:
    """Return the built-in provider specs in registry order.

    Raises:
        ValueError: If a data file is malformed, a listed provider has no file,
            or a file's ``name`` does not match its file name.
    """
    directory = resources.files("cloud_metadata.providers") / "data"
    index = _fields(
        _read_json(directory, _INDEX), _INDEX, required=("providers",), optional=()
    )
    names = _strings(index["providers"], f"{_INDEX}: providers")
    specs = []
    for name in names:
        filename = f"{name}.json"
        spec = spec_from_dict(_read_json(directory, filename), filename)
        if spec.name != name:
            msg = f"{filename}: name {spec.name!r} does not match the file name"
            raise ValueError(msg)
        specs.append(spec)
    return tuple(specs)
