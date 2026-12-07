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

"""The ``cloud-metadata`` command line tool.

Values are written to stdout on their own, so the output works in shell
substitution. Messages go to stderr.
"""

import argparse
import json
import sys
from collections.abc import Callable, Sequence

import cloud_metadata as cm
from cloud_metadata import formatting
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

PROG = "cloud-metadata"

EXIT_OK = 0
EXIT_ERROR = 1
EXIT_PROVIDER = 2
EXIT_KEY = 3
EXIT_IMDS = 4


def exit_code(error: BaseException) -> int:
    """Map an exception to the process exit code."""
    # An unknown document, a bad expression, a bad identity request and a bad
    # path are usage errors.
    if isinstance(
        error,
        ProviderNotDetected
        | DocumentNotFound
        | InvalidApiVersion
        | InvalidExpression
        | InvalidIdentityRequest
        | InvalidPath,
    ):
        return EXIT_PROVIDER
    if isinstance(error, KeyNotAvailable):
        return EXIT_KEY
    if isinstance(error, MetadataUnavailable):
        return EXIT_IMDS
    return EXIT_ERROR


def _provider(args: argparse.Namespace) -> int:
    print(cm.detect_provider(timeout=args.timeout))
    return EXIT_OK


def _print_list(values: Sequence[str], fmt: str, name: str) -> None:
    """Print a list of values. ``text`` is one per line, and nothing if empty."""
    if fmt == "text":
        for value in values:
            print(value)
    else:
        print(formatting.render_list(values, fmt, name=name))


def _keys(args: argparse.Namespace) -> int:
    keys = cm.keys(provider=args.provider, timeout=args.timeout)
    _print_list(keys, args.format, "key")
    return EXIT_OK


def _versions(args: argparse.Namespace) -> int:
    versions = cm.api_versions(provider=args.provider, timeout=args.timeout)
    _print_list(versions, args.format, "version")
    return EXIT_OK


def _get(args: argparse.Namespace) -> int:
    value = cm.get(
        args.key,
        provider=args.provider,
        timeout=args.timeout,
        api_version=args.api_version,
    )
    print(formatting.render([(args.key, value)], args.format))
    return EXIT_OK


def _print_value(value: object, fmt: str) -> None:
    """Print a string as it is and any other value as JSON.

    With ``json``, a string is JSON too.
    """
    if isinstance(value, str) and fmt == "text":
        print(value)
    else:
        print(json.dumps(value, indent=2))


def _query(args: argparse.Namespace) -> int:
    value = cm.query(
        args.expression,
        document=args.document,
        provider=args.provider,
        timeout=args.timeout,
        api_version=args.api_version,
    )
    _print_value(value, args.format)
    return EXIT_OK


def _raw(args: argparse.Namespace) -> int:
    value = cm.raw(
        document=args.document,
        provider=args.provider,
        timeout=args.timeout,
        api_version=args.api_version,
    )
    _print_value(value, args.format)
    return EXIT_OK


def _fetch(args: argparse.Namespace) -> int:
    value = cm.fetch(args.path, provider=args.provider, timeout=args.timeout)
    print(formatting.render([("value", value)], args.format))
    return EXIT_OK


def _identity(args: argparse.Namespace) -> int:
    params: dict[str, str] = {}
    for name, value in args.param or ():
        if name in params:
            msg = f"parameter {name!r} was given more than once"
            raise InvalidIdentityRequest(msg)
        params[name] = value
    value = cm.identity(
        args.name,
        params=params,
        provider=args.provider,
        timeout=args.timeout,
        api_version=args.api_version,
    )
    print(formatting.render([(args.name, value)], args.format))
    return EXIT_OK


def _key_value(text: str) -> tuple[str, str]:
    name, separator, value = text.partition("=")
    if not separator or not name:
        msg = f"expected KEY=VALUE, got {text!r}"
        raise argparse.ArgumentTypeError(msg)
    return name, value


def _format_type(allowed: tuple[str, ...]) -> Callable[[str], str]:
    """Return an argparse type that accepts only the given formats."""

    def convert(text: str) -> str:
        if text not in allowed:
            msg = f"expected {_join_or(allowed)}, got {text!r}"
            raise argparse.ArgumentTypeError(msg)
        return text

    return convert


def _positive_float(text: str) -> float:
    try:
        value = float(text)
    except ValueError:
        value = 0.0
    if not value > 0:
        msg = f"expected a number of seconds greater than 0, got {text!r}"
        raise argparse.ArgumentTypeError(msg)
    return value


def _option_parents() -> tuple[argparse.ArgumentParser, argparse.ArgumentParser]:
    """Return the parsers with only ``--timeout`` and with both options."""
    timeout = argparse.ArgumentParser(add_help=False)
    timeout.add_argument(
        "--timeout",
        type=_positive_float,
        metavar="N",
        help="seconds to wait for each request (default: 2)",
    )
    both = argparse.ArgumentParser(add_help=False, parents=[timeout])
    both.add_argument(
        "--provider",
        metavar="P",
        help="provider name, instead of detecting it (default: detect)",
    )
    return timeout, both


def _join_or(items: tuple[str, ...]) -> str:
    return ", ".join(items[:-1]) + " or " + items[-1] if len(items) > 1 else items[0]


def build_parser() -> argparse.ArgumentParser:
    """Build the argument parser."""
    parser = argparse.ArgumentParser(
        prog=PROG,
        description="Print instance metadata in the same way on every public cloud.",
    )
    parser.add_argument(
        "--version",
        action="version",
        version=f"{PROG} {cm.__version__}",
    )
    commands = parser.add_subparsers(dest="command", required=True, metavar="COMMAND")
    handlers: dict[str, Callable[[argparse.Namespace], int]] = {
        "get": _get,
        "provider": _provider,
        "keys": _keys,
        "query": _query,
        "raw": _raw,
        "fetch": _fetch,
        "identity": _identity,
        "versions": _versions,
    }
    helps = {
        "get": "print the value of a standard key, for example private-ipv4",
        "provider": "print the detected cloud provider",
        "keys": "print the standard keys the provider supports",
        "query": "evaluate a JMESPath expression against a metadata document",
        "raw": "print a metadata document without evaluating anything",
        "fetch": "request one path of the metadata service and print the answer",
        "identity": "request a signed proof of identity, such as a token",
        "versions": "print the API versions that the metadata service lists",
    }
    timeout_only, both = _option_parents()
    for name, handler in handlers.items():
        sub = commands.add_parser(
            name,
            help=helps[name],
            description=helps[name],
            parents=[timeout_only if name == "provider" else both],
        )
        sub.set_defaults(handler=handler)
        if name == "get":
            sub.add_argument("key", help="standard key, see the keys command")
        if name == "query":
            sub.add_argument("expression", help="JMESPath expression")
        if name == "fetch":
            sub.add_argument("path", help="path to request, starting with /")
        if name == "identity":
            sub.add_argument("name", help="identity to request, for example token")
            sub.add_argument(
                "--param",
                action="append",
                type=_key_value,
                metavar="KEY=VALUE",
                help="request parameter, can be repeated",
            )
        if name in ("query", "raw"):
            sub.add_argument(
                "--document",
                metavar="NAME",
                help="document to use (default: the provider's primary document)",
            )
        if name in ("get", "query", "raw", "identity"):
            sub.add_argument(
                "--api-version",
                metavar="V",
                help="API version of the metadata service (default: the provider's)",
            )
        if name != "provider":
            allowed = (
                ("text", "json") if name in ("query", "raw") else formatting.FORMATS
            )
            sub.add_argument(
                "--format",
                type=_format_type(allowed),
                default="text",
                metavar="FORMAT",
                help=f"output format: {_join_or(allowed)} (default: text)",
            )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    """Run the command line tool and return the exit code."""
    args = build_parser().parse_args(argv)
    try:
        handler: Callable[[argparse.Namespace], int] = args.handler
        return handler(args)
    except CloudMetadataError as err:
        print(f"{PROG}: error: {err}", file=sys.stderr)
        return exit_code(err)


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
