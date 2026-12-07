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
#
# The tree of options and the rules that choose a path are derived from
# gcemetadata, Copyright (c) 2017 SUSE LLC, Robert Schweikert, which is
# licensed under the same terms.

"""The metadata tree and the query rules of the old gcemetadata tool.

The old tool walks the directory listings of the metadata server and makes one
command line option of every leaf. A name can occur more than once, for example
``id`` is the instance and a license, so the rules that choose one are part of
the output and are kept as they were. Only what crashed the old tool is fixed.
This module reads through ``cloud_metadata.engine``, so the headers, the base
URLs and the proxy handling are the ones of cloud-metadata.
"""

from typing import Any

import cloud_metadata as cm
from cloud_metadata import engine, registry
from cloud_metadata.errors import (
    CloudMetadataError,
    KeyNotAvailable,
    MetadataUnavailable,
)

# The old tool waited 20 seconds for each request. The default of cloud-metadata
# is 2, which would turn a slow answer into "unavailable".
TIMEOUT = 5.0
API = "computeMetadata"
DEFAULT_API_VERSION = "v1"
CATEGORIES = ("project/", "instance/")
# Directories whose entries are numbered, and the option that selects one.
ID_DIRS = ("disks/", "network-interfaces/", "licenses/")
# A listing that goes deeper than this is not a metadata tree.
MAX_DEPTH = 16

Node = dict[str, Any]


class GCEMetadataError(Exception):
    """A metadata query or a command line value is not valid."""


def _generate_list(text: str | None) -> list[str]:
    """Return the entries of a listing, without the trailing ``/``."""
    if not text:
        return []
    return [line.rstrip("/") for line in text.split("\n") if line]


class GCEMetadata:
    """Query the metadata server the way the old gcemetadata tool did."""

    def __init__(
        self, api_version: str = DEFAULT_API_VERSION, *, timeout: float = TIMEOUT
    ) -> None:
        """Connect, check the API version and read the tree of options.

        Raises:
            GCEMetadataError: If the metadata server cannot be reached or does
                not have the API version.
        """
        self.apiv = api_version
        self.timeout = timeout
        self.spec = registry.get_spec("google")
        self.default_ids = "0"
        self.disk_data_shown: list[str] = []
        self.license_data_shown: list[str] = []
        self.net_data_shown: list[str] = []
        self.disk_dev_id: str | None = None
        self.license_id: str | None = None
        self.net_dev_id: str | None = None
        self.subnet_id: str | None = None
        self.identity_arg: str | None = None
        self.identity_format = "standard"
        self.identity_licenses = "FALSE"
        self.query_disk_data = False
        self.query_license_data = False
        self.query_net_data = False
        self.query_category = ""
        self.options: dict[str, Node | None] = {}

        try:
            versions = cm.api_versions(provider="google", timeout=timeout)
        except KeyNotAvailable:
            versions = ()
        except MetadataUnavailable as err:
            msg = "Could not connect to: metadata.google.internal"
            raise GCEMetadataError(msg) from err
        if api_version not in versions:
            msg = f'Given API version "{api_version}" not available'
            raise GCEMetadataError(msg)
        for category in CATEGORIES:
            self.options[category] = self._add_options(category)

    # -- reading the server ------------------------------------------------

    def _get(self, uri: str) -> str | None:
        """Return the body for a path below the API version, or None."""
        path = f"/{API}/{self.apiv}/{uri}"
        try:
            return engine.request(self.spec, path, timeout=self.timeout).body
        except (MetadataUnavailable, ValueError):
            return None

    def _add_options(
        self, path: str, option_entry: str | None = None, depth: int = 0
    ) -> Node | None:
        """Collect all options in the given directory."""
        options: Node = {}
        value = self._get(path)
        if not value or depth > MAX_DEPTH:
            return None
        for item in value.split("\n"):
            if not item:
                continue
            if item[-1] != "/" and not item[0].isdigit():
                options[item] = path
            elif item in ID_DIRS:
                options[item[:-1]] = self._add_options(path + item, None, depth + 1)
            else:
                self._add_sub_options(options, path, item, option_entry, depth)
        return options

    def _add_sub_options(
        self,
        options: Node,
        path: str,
        item: str,
        option_entry: str | None,
        depth: int,
    ) -> None:
        """Add a directory that is not one of the numbered ones.

        An entry such as ``0/`` is a numbered one. It is kept as a tree of its
        own, unless it has the number of the entry that it is in: the access
        config 0 of the network interface 0 is merged into the interface. A
        directory of a service account is never numbered, because the name of
        an account can start with a digit.
        """
        ident = item.rstrip("/")
        numbered = item[0].isdigit() and "service-account" not in path
        if numbered:
            next_level = self._add_options(path + item, ident, depth + 1)
        elif option_entry:
            next_level = self._add_options(path + item, option_entry, depth + 1)
        else:
            next_level = self._add_options(path + item, None, depth + 1)
        if not next_level:
            return
        if numbered and ident != option_entry:
            options[ident] = next_level
        else:
            options.update(next_level)

    # -- the tree ----------------------------------------------------------

    def _category(self) -> Node:
        return self.options.get(self.query_category) or {}

    def _flat(self, tree: Node | None = None) -> list[str]:
        """Flatten the tree into the list of all option names."""
        names: list[str] = []
        for name, node in (self.options if tree is None else tree).items():
            if isinstance(node, dict):
                names += self._flat(node)
            names.append(name)
        return names

    def get_flattened_opts(self) -> list[str]:
        """Return the names of all options of the tree."""
        return self._flat(
            {key: value for key, value in self.options.items() if value is not None}
        )

    def get_api_map(self) -> dict[str, Node | None]:
        """Return the tree of options of both categories."""
        return self.options

    def get_option_categories(self) -> list[str]:
        """Return the categories that can be queried."""
        return list(CATEGORIES)

    def get_available_api_versions(self) -> list[str] | None:
        """Return the API versions of the server, or None if there are none."""
        try:
            versions = cm.api_versions(provider="google", timeout=self.timeout)
        except (KeyNotAvailable, MetadataUnavailable):
            return None
        return list(versions) or None

    def get_version(self) -> str:
        """Return the version of the tool."""
        return cm.__version__

    # -- numbered entries ----------------------------------------------------

    def _get_item_id_list(self, item_name: str) -> list[str]:
        """Return the numbers of the disks, licenses or network interfaces."""
        return _generate_list(self._get(f"instance/{item_name}/"))

    def _get_item_suboptions(self, query_item: str) -> list[str]:
        """Return the names that the entries of a directory have."""
        data = self._category().get(query_item)
        names: list[str] = []
        if not data:
            return names
        for entry in data.values():
            if not isinstance(entry, dict):
                continue
            names.extend(name for name in entry if name not in names)
        return names

    def _entry(self, key: str, ident: str | None) -> Node | None:
        """Return the tree of one disk, license or network interface."""
        entry = (self._category().get(key) or {}).get(
            self.default_ids if ident is None else ident
        )
        return entry if isinstance(entry, dict) else None

    def _get_path_from_suboption(self, option: str) -> Any:
        """Find the option in the tree of a disk, license or network interface."""
        if option in self._get_item_suboptions("disks"):
            self.disk_data_shown.append(option)
            return (self._entry("disks", self.disk_dev_id) or {}).get(option)
        if option in self._get_item_suboptions("licenses"):
            self.license_data_shown.append(option)
            return (self._entry("licenses", self.license_id) or {}).get(option)
        if option in self._get_item_suboptions("network-interfaces"):
            self.net_data_shown.append(option)
            entry = self._entry("network-interfaces", self.net_dev_id)
            if entry is not None and self.subnet_id is not None:
                entry = entry.get(self.subnet_id)
            return (entry if isinstance(entry, dict) else {}).get(option)
        return None

    def _sub_options_wanted(self, option: str) -> bool:
        """Return True if a number was given and the option was not shown yet."""
        asked = self.query_disk_data or self.query_license_data or self.query_net_data
        shown = (
            option in self.disk_data_shown
            or option in self.license_data_shown
            or option in self.net_data_shown
        )
        return asked and not shown

    def _identity(self) -> str | None:
        """Return the identity token of the default service account."""
        # Without --identity the old tool asked for the audience "None", and the
        # server issued a token for it. The output keeps that.
        params = {
            "audience": str(self.identity_arg),
            "format": self.identity_format,
            "licenses": self.identity_licenses,
        }
        try:
            return cm.identity(
                "token",
                params=params,
                provider="google",
                timeout=self.timeout,
                api_version=self.apiv,
            )
        except CloudMetadataError:
            return None

    def get(self, option: str) -> str | list[str] | None:
        """Return the value of an option, or None if it has none.

        Raises:
            GCEMetadataError: If the tree has no path for the option.
        """
        if option not in self._flat():
            return None
        if option in ("disks", "network-interfaces", "licenses"):
            return self._get_item_id_list(option)
        # A name like "id" is a top level one and one of a license. A number
        # that was given selects the entry, and the names already shown are
        # left to the top level, so the same name can be asked for twice.
        path: Any = None
        if self._sub_options_wanted(option):
            path = self._get_path_from_suboption(option)
            if isinstance(path, dict):
                return "".join(
                    part
                    for key, uri in path.items()
                    if (part := self._get(uri + key)) is not None
                )
        if not path:
            path = self._category().get(option)
        if not path:
            path = self._get_path_from_suboption(option)
        if not path or not isinstance(path, str):
            msg = f'No query path for option "{option}", please file a bug'
            raise GCEMetadataError(msg)
        if option == "identity":
            return self._identity()
        return self._get(path + option)

    # -- settings --------------------------------------------------------------

    def query_all_sub_options(self, on_off: bool = False) -> None:  # noqa: FBT001, FBT002
        """Enable the numbered entries for all options."""
        if on_off:
            self.query_disk_data = True
            self.query_license_data = True
            self.query_net_data = True

    def set_data_category(self, category: str) -> None:
        """Choose the category to query: ``project`` or ``instance``."""
        if not category.endswith("/"):
            category += "/"
        if category not in CATEGORIES:
            msg = f'Query option "{category}" invalid, must be '
            msg += f"one of {list(CATEGORIES)}"
            raise GCEMetadataError(msg)
        self.query_category = category

    def set_disk_device(self, disk_id: str) -> None:
        """Choose the disk to query."""
        known = self._get_item_id_list("disks")
        if disk_id not in known:
            msg = f'Requested device "{disk_id}" not available for query. '
            msg += f"Available disks: {known}"
            raise GCEMetadataError(msg)
        self.disk_dev_id = disk_id
        self.query_disk_data = True
        self.disk_data_shown = []

    def set_identity_arg(self, audience: str) -> None:
        """Set the audience of the identity token."""
        self.identity_arg = audience

    def set_identity_format(self, id_format: str) -> None:
        """Set the format of the identity token, full or standard."""
        self.identity_format = id_format

    def set_identity_licenses(self, id_licenses: str) -> None:
        """Set the licenses of the identity token, TRUE or FALSE."""
        self.identity_licenses = id_licenses

    def set_license_id(self, license_id: str) -> None:
        """Choose the license to query."""
        known = self._get_item_id_list("licenses")
        if license_id not in known:
            msg = f'Requested license "{license_id}" '
            msg += "not available for query.  "
            msg += f"Available license: {known}"
            raise GCEMetadataError(msg)
        self.license_id = license_id
        self.query_license_data = True
        self.license_data_shown = []

    def set_net_device(self, net_dev_id: str) -> None:
        """Choose the network interface to query."""
        known = self._get_item_id_list("network-interfaces")
        if net_dev_id not in known:
            msg = f'Requested device "{net_dev_id}" not available for '
            msg += f"query. Available network interfaces: {known}"
            raise GCEMetadataError(msg)
        self.net_dev_id = net_dev_id
        self.query_net_data = True
        self.net_data_shown = []

    def set_subnet(self, subnet_id: str) -> None:
        """Choose the access config of the network interface to query."""
        if self.net_dev_id is None:
            msg = "When specifying the subnet the network device to query "
            msg += 'must also be specified with "--netid"'
            raise GCEMetadataError(msg)
        self.subnet_id = subnet_id
        self.query_net_data = True
        self.net_data_shown = []
