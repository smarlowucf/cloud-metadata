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

"""Render names and values as text, JSON or XML.

The ``cloud-metadata`` command uses this for ``--format``. Tools that wrap
cloud-metadata can use it to print their own name and value pairs.
"""

import json
import re
from collections.abc import Sequence
from xml.sax.saxutils import escape

FORMATS = ("text", "json", "xml")

# The names that XML allows, without a colon and without non-ASCII letters.
_XML_NAME = re.compile(r"[A-Za-z_][A-Za-z0-9._-]*")


def _check_format(fmt: str) -> None:
    if fmt not in FORMATS:
        msg = f"format must be one of {', '.join(FORMATS)}, got {fmt!r}"
        raise ValueError(msg)


def _xml_element(name: str, value: str) -> str:
    if _XML_NAME.fullmatch(name) is None:
        msg = f"{name!r} cannot be the name of an XML element"
        raise ValueError(msg)
    return f"<{name}>{escape(value)}</{name}>"


def render(pairs: Sequence[tuple[str, str]], fmt: str, *, prefix: bool = False) -> str:
    """Return name and value pairs as text, JSON or XML, without a final newline.

    Args:
        pairs: The names and values, in output order.
        fmt: ``text``, ``json`` or ``xml``.
        prefix: For ``text``, write ``name: value`` instead of only the value.

    ``json`` is an object that maps each name to its value, indented by two
    spaces. A name that occurs twice is written twice, so use ``xml`` or
    ``text`` for pairs that repeat. ``xml`` is one ``<name>value</name>``
    element per line, with ``&``, ``<`` and ``>`` in the value escaped, and no
    root element.

    Raises:
        ValueError: If ``fmt`` is unknown, or ``fmt`` is ``xml`` and a name is
            not a valid XML element name.
    """
    _check_format(fmt)
    if fmt == "text":
        if prefix:
            return "\n".join(f"{name}: {value}" for name, value in pairs)
        return "\n".join(value for _, value in pairs)
    if fmt == "xml":
        return "\n".join(_xml_element(name, value) for name, value in pairs)
    if not pairs:
        return "{}"
    # json.dumps cannot write a name twice, so the object is put together here.
    lines = [f"  {json.dumps(name)}: {json.dumps(value)}" for name, value in pairs]
    return "{\n" + ",\n".join(lines) + "\n}"


def render_list(values: Sequence[str], fmt: str, *, name: str = "item") -> str:
    """Return a list of values as text, JSON or XML, without a final newline.

    ``text`` is one value per line, ``json`` is an array indented by two
    spaces, and ``xml`` is one ``<name>value</name>`` element per line.

    Raises:
        ValueError: If ``fmt`` is unknown, or ``fmt`` is ``xml`` and ``name`` is
            not a valid XML element name.
    """
    _check_format(fmt)
    if fmt == "text":
        return "\n".join(values)
    if fmt == "xml":
        return "\n".join(_xml_element(name, value) for value in values)
    return json.dumps(list(values), indent=2)
