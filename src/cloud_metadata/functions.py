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
These are the only non-data extension point for provider expressions.

``jmespath`` is imported only when :func:`get_options` is first called, so
importing this module is cheap.
"""

import re
from functools import cache
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    import jmespath

_ZONE_SUFFIX = re.compile(r"-[a-z]$")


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


@cache
def get_options() -> "jmespath.Options":
    """Return JMESPath options with the custom functions registered."""
    import jmespath  # noqa: PLC0415 - lazy, see module docstring
    import jmespath.functions  # noqa: PLC0415

    string_or_null = {"types": ["string", "null"]}

    class CloudMetadataFunctions(jmespath.functions.Functions):
        @jmespath.functions.signature(string_or_null)
        def _func_basename(self, path):
            return basename(path)

        @jmespath.functions.signature(string_or_null)
        def _func_strip_zone_suffix(self, zone):
            return strip_zone_suffix(zone)

    return jmespath.Options(custom_functions=CloudMetadataFunctions())
