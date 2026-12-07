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
# The command line and the output are those of gcemetadata, Copyright (c) 2017
# SUSE LLC, Robert Schweikert, which is licensed under the same terms.

"""The ``gcemetadata`` command, on top of cloud-metadata.

It accepts the options of the older gcemetadata tool and prints what that tool
printed, so scripts that use it keep working. The options other than the ones
listed below come from the directory listings of the metadata server, one for
every entry. Without options everything is printed. Any other option needs
``--query project`` or ``--query instance``.

The messages that are not output (errors and the usage text on a mistake) go to
stderr. The tool did not fix every old mistake: see the man page.
"""

import getopt
import sys
from collections.abc import Callable, Iterator, Sequence
from typing import TextIO

from cloud_metadata.compat._gce import (
    DEFAULT_API_VERSION,
    GCEMetadata,
    GCEMetadataError,
    Node,
)

PROG = "gcemetadata"
DESCRIPTION = """\
Query and display GCE metadata related to the instance

If no options are specified, all will be displayed."""
# The options that do not come from the metadata server.
GENERAL_OPTIONS = (
    "help",
    "identity-format=",
    "identity-licenses=",
    "listapis",
    "output=",
    "version",
    "xml",
)
STATIC_HELP = (
    ("-a, --api VERSION", "version of the metadata server API (default v1)"),
    ("-h, --help", "print this help"),
    ("-l, --listapis", "list the API versions of the server"),
    ("-o, --output FILE", "write the output to FILE"),
    ("-q, --query CATEGORY", "project or instance, needed for any option above"),
    ("-v, --version", "print the version"),
    ("-x, --xml", "print XML snippets"),
    ("--diskid ID", "disk that the disk options use (see --disks)"),
    ("--licenseid ID", "license that the license options use"),
    ("--netid ID", "network interface that its options use"),
    ("--subnetid ID", "access config of the network interface, with --netid"),
    ("--identity VALUE", "audience of the identity token, and print the token"),
    ("--identity-format FMT", "full or standard (default standard)"),
    ("--identity-licenses VAL", "TRUE or FALSE (default FALSE)"),
)
ID_FLAGS = {"disks": "diskid", "network-interfaces": "netid", "licenses": "licenseid"}
INDENT = "    "
UNAVAILABLE = "unavailable"


class _Exit(Exception):
    """Stop with an exit status."""

    def __init__(self, code: int) -> None:
        super().__init__(code)
        self.code = code


def _error(message: object) -> None:
    print(message, file=sys.stderr)


def _api_option(argv: list[str]) -> str | None:
    """Take ``-a V``, ``--api V`` or ``--api=V`` out of the arguments.

    The API version has to be known before the options can be read, because
    the options come from the server.
    """
    for pos, arg in enumerate(argv):
        if arg in ("-a", "--api"):
            if pos + 1 >= len(argv):
                _error(f"option {arg} requires an argument")
                raise _Exit(1)
            value = argv[pos + 1]
            del argv[pos : pos + 2]
            return value.strip()
        if arg.startswith("--api="):
            del argv[pos]
            return arg[len("--api=") :].strip()
    return None


def _tree_lines(tree: Node, level: int, previous: str | None = None) -> Iterator[str]:
    """Return the lines that show the options of a tree, as the old help did."""
    for name, node in tree.items():
        pad = INDENT * level
        if isinstance(node, dict) and name in ID_FLAGS:
            yield f"{pad}--{name}"
            for ident in sorted(node):
                yield f"{pad}{INDENT}--{ID_FLAGS[name]} {ident}"
                if isinstance(node[ident], dict):
                    yield from _tree_lines(node[ident], level + 2, name)
        elif isinstance(node, dict):
            if previous == "network-interfaces":
                yield f"{pad}--subnetid {name}"
                yield from _tree_lines(node, level + 2)
            else:
                yield from _tree_lines(node, level)
        else:
            yield f"{pad}--{name}" + (" VALUE" if name == "identity" else "")


def usage(meta: GCEMetadata, out: TextIO, error: object = None) -> None:
    """Print the options. With an error, print it to stderr first."""
    if error:
        print("Error:", error, file=sys.stderr)
    print(f"Syntax: {PROG} [--options]", file=out)
    print(DESCRIPTION, file=out)
    print("Options:", file=out)
    api_map = meta.get_api_map()
    for category in meta.get_option_categories():
        print(f"{INDENT}--query {category[:-1]}", file=out)
        for line in _tree_lines(api_map[category] or {}, 2):
            print(line, file=out)
    print(f"{INDENT}General options:", file=out)
    for flags, text in STATIC_HELP:
        print(f"{INDENT * 2}{flags:<26}{text}", file=out)


class _Query:
    """The options of one command line, and what they ask for."""

    def __init__(self, meta: GCEMetadata) -> None:
        self.meta = meta
        self.found_query = False
        self.xml = False
        self.out_file: str | None = None
        self.metaopts: list[str] = []
        self.handlers: dict[str, Callable[[str], bool]] = {}
        for names, handler in (
            (("-h", "--help"), self._help),
            (("-l", "--listapis"), self._listapis),
            (("--diskid",), self._id_setter(meta.set_disk_device)),
            (("--licenseid",), self._id_setter(meta.set_license_id)),
            (("--netid",), self._id_setter(meta.set_net_device)),
            (("--subnetid",), self._id_setter(meta.set_subnet)),
            (("--identity",), self._identity),
            (("--identity-format",), self._identity_format),
            (("--identity-licenses",), self._identity_licenses),
            (("-o", "--output"), self._output),
            (("-q", "--query"), self._query),
            (("-v", "--version"), self._version),
            (("-x", "--xml"), self._xml),
        ):
            for name in names:
                self.handlers[name] = handler

    def apply(self, opts: list[tuple[str, str]]) -> None:
        """Apply the options in the order given."""
        for opt, val in opts:
            handler = self.handlers.get(opt)
            if handler is None or handler(val):
                self.metaopts.append(opt.replace("--", "").replace("=", ""))

    def _fail(self, error: object) -> None:
        usage(self.meta, sys.stderr, error)
        raise _Exit(1)

    def _help(self, _: str) -> bool:
        usage(self.meta, sys.stdout)
        raise _Exit(0)

    def _listapis(self, _: str) -> bool:
        apis = self.meta.get_available_api_versions()
        if apis:
            print("Available APIs:")
            for api in apis:
                print(f"{INDENT}{api}")
        else:
            print("No APIs available")
        raise _Exit(0)

    def _id_setter(self, setter: Callable[[str], None]) -> Callable[[str], bool]:
        def handle(val: str) -> bool:
            try:
                setter(val)
            except GCEMetadataError as err:
                self._fail(err)
            return False

        return handle

    def _identity(self, val: str) -> bool:
        if not val:
            _error("--identity argument must have a value")
            raise _Exit(1)
        self.meta.set_identity_arg(val)
        return True

    def _choice(
        self, name: str, val: str, allowed: list[str], setter: Callable[[str], None]
    ) -> bool:
        if val not in allowed:
            _error(f'--{name} possible values: "{allowed}"')
            raise _Exit(1)
        setter(val)
        return False

    def _identity_format(self, val: str) -> bool:
        return self._choice(
            "identity-format", val, ["full", "standard"], self.meta.set_identity_format
        )

    def _identity_licenses(self, val: str) -> bool:
        return self._choice(
            "identity-licenses", val, ["TRUE", "FALSE"], self.meta.set_identity_licenses
        )

    def _output(self, val: str) -> bool:
        self.out_file = val
        return False

    def _query(self, val: str) -> bool:
        self.found_query = True
        try:
            self.meta.set_data_category(val)
        except GCEMetadataError as err:
            self._fail(err)
        return False

    def _version(self, _: str) -> bool:
        print(self.meta.get_version())
        raise _Exit(0)

    def _xml(self, _: str) -> bool:
        self.xml = True
        return False


def _value(meta: GCEMetadata, name: str) -> str | list[str]:
    """Return the value of an option. Say so if it has none or is an error."""
    value = None
    try:
        value = meta.get(name)
    except GCEMetadataError as err:
        print("Error:", err, file=sys.stderr)
    return value or UNAVAILABLE


def _render(meta: GCEMetadata, names: Sequence[str], *, xml: bool, prefix: bool) -> str:
    """Return the values of the options as text or as XML snippets."""
    data = ""
    for name in names:
        value = _value(meta, name)
        if xml:
            data += f"<{name}>{value}</{name}>\n"
        elif prefix:
            data += f"{name}: {value}\n"
        else:
            data += f"{value}\n"
    return data


def _dump(meta: GCEMetadata, *, xml: bool) -> str:
    """Return every option, including the ones of all disks and interfaces."""
    meta.query_all_sub_options(on_off=True)
    api_map = meta.get_api_map()
    data = ""
    for category in sorted(meta.get_option_categories()):
        meta.set_data_category(category)
        for option, item in (api_map[category] or {}).items():
            if not isinstance(item, dict):
                data += _render(meta, [option], xml=xml, prefix=True)
                continue
            for query_id, entry in item.items():
                try:
                    if option == "disks":
                        meta.set_disk_device(query_id)
                    elif option == "licenses":
                        meta.set_license_id(query_id)
                    else:
                        meta.set_net_device(query_id)
                except GCEMetadataError as err:
                    print("Error:", err, file=sys.stderr)
                    continue
                if isinstance(entry, dict):
                    data += _render(meta, list(entry), xml=xml, prefix=True)
    return data


def _write(path: str | None, data: str, failure: str) -> int:
    """Write the data to stdout or to a file. Return the exit status."""
    if path is None:
        sys.stdout.write(data)
        return 0
    try:
        with open(path, "w", encoding="utf-8") as out:
            out.write(data)
    except OSError:
        _error(failure.format(path=path))
        return 1
    return 0


def _only_dump(opts: list[tuple[str, str]]) -> tuple[bool, str | None] | None:
    """Return (xml, file) if the options ask for everything, else None.

    That is one of --output and --xml, or both with a file name.
    """
    outs, xmls = ("-o", "--output"), ("-x", "--xml")
    if len(opts) == 1 and opts[0][0] in outs + xmls:
        opt, val = opts[0]
        return opt in xmls, (val if opt in outs else None)
    if len(opts) == 2:  # noqa: PLR2004
        out_file = next((val for opt, val in opts if opt in outs), None)
        if out_file and any(opt in xmls for opt, _ in opts):
            return True, out_file
    return None


def _parse(meta: GCEMetadata, argv: list[str]) -> list[tuple[str, str]]:
    """Read the options. The tree of the server says which ones exist."""
    names = meta.get_flattened_opts() + list(GENERAL_OPTIONS)
    names += ["diskid=", "licenseid=", "netid=", "query=", "subnetid="]
    # identity takes a value. It is there only if the server has it.
    longopts = [f"{n}=" if n == "identity" else n for n in names]
    # With no identity option the format and licenses could not be used, and the
    # value of the next option would be taken for it. Say that instead.
    if (
        "--identity-format" in argv or "--identity-licenses" in argv
    ) and "identity=" not in longopts:
        _error("Unable to access instance identity information")
        raise _Exit(1)
    try:
        opts, _ = getopt.gnu_getopt(argv, "hlo:vq:x", longopts)
    except getopt.GetoptError as err:
        usage(meta, sys.stderr, err)
        raise _Exit(1) from err
    return opts


def _run(argv: list[str]) -> int:
    api = _api_option(argv)
    try:
        meta = GCEMetadata(api or DEFAULT_API_VERSION)
    except GCEMetadataError as err:
        if "-v" in argv or "--version" in argv:
            from cloud_metadata import __version__  # noqa: PLC0415

            print(__version__)
            return 0
        _error(err)
        return 1
    opts = _parse(meta, argv)
    dump = _only_dump(opts)
    if not opts or dump is not None:
        xml, out_file = dump or (False, None)
        return _write(out_file, _dump(meta, xml=xml), 'Could not write file "{path}"')
    query = _Query(meta)
    query.apply(opts)
    if not query.found_query:
        _error("The use of --query is required.")
        return 1
    data = _render(
        meta, query.metaopts, xml=query.xml, prefix=query.out_file is not None
    )
    return _write(query.out_file, data, 'Unable to open file "{path}" for writing')


def main(argv: Sequence[str] | None = None) -> int:
    """Run the command and return the exit status."""
    try:
        return _run(list(sys.argv[1:] if argv is None else argv))
    except _Exit as stop:
        return stop.code


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
