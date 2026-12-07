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

"""Write what the Python command line tool prints, for the Go tests to match.

Run from the repository root:

    poetry run python go/scripts/gen_cli_corpus.py

Each case is a command line, an environment and a fake metadata service (a
scenario of routes, like ``FakeImds`` in ``tests/conftest.py``), and the
standard output, standard error and exit status of the Python tool. The Go
tests in ``go/internal/cli`` replay every case against the Go tool.

The two tools use different HTTP libraries, so the text of a connection error
or of a JSON or JMESPath syntax error differs. ``NORMALIZE`` cuts those parts
off, in the same way on both sides. The output is deterministic.
"""

import contextlib
import io
import json
import logging
import os
import re
import sys
import tempfile
import urllib.error
import urllib.parse
from pathlib import Path

from cloud_metadata import _http, cli, detect, engine, registry
from cloud_metadata.providers._spec import STANDARD_KEYS

ROOT = Path(__file__).parent.parent.parent
FIXTURES = ROOT / "tests/fixtures"
OUT = Path(__file__).parent.parent / "internal/cli/testdata/corpus.json"

# Applied to standard error, line by line, on both sides.
NORMALIZE = [
    {"pattern": "failed: .*", "replace": "failed: <detail>"},
    {"pattern": "is not valid JSON: .*", "replace": "is not valid JSON: <detail>"},
    # Python's message has more lines, with a caret under the error.
    {
        "pattern": "invalid expression [\\s\\S]*",
        "replace": "invalid expression <detail>",
    },
]

# provider -> document name -> fixture file in tests/fixtures/<provider>/
DOCUMENTS = {
    "amazon": {
        "identity": "identity.json",
        "local-ipv4": "local-ipv4.txt",
        "public-ipv4": "public-ipv4.txt",
        "ipv6": "ipv6.txt",
        "hostname": "hostname.txt",
    },
    "microsoft": {"instance": "instance.json"},
    "google": {"instance": "instance.json", "project": "project.json"},
    "oracle": {"instance": "instance.json", "vnics": "vnics.json"},
    "alibaba": {
        "instance-id": "instance-id.txt",
        "instance-type": "instance-type.txt",
        "region-id": "region-id.txt",
        "zone-id": "zone-id.txt",
        "private-ipv4": "private-ipv4.txt",
        "public-ipv4": "public-ipv4.txt",
        "hostname": "hostname.txt",
        "image-id": "image-id.txt",
        "mac": "mac.txt",
        "ipv6s": "ipv6s.txt",
    },
}

SCENARIOS: dict[str, list[dict]] = {}
CASES: list[dict] = []


def ok(body: str, status: int = 200) -> dict:
    """An outcome that answers."""
    return {"status": status, "body": body}


def route(method: str, url: str, *outcomes: dict, require: str = "") -> dict:
    """A route of a scenario."""
    return {
        "method": method,
        "url": url,
        "outcomes": list(outcomes),
        "require_header": require,
    }


def read(provider: str, document: str) -> str:
    """The fixture of a document."""
    return (FIXTURES / provider / DOCUMENTS[provider][document]).read_text()


def versioned(spec, path: str, version: str | None = None) -> str:
    """Put an API version (by default the provider's) into a path."""
    if spec.api_version is None:
        return path
    return path.replace("{api_version}", version or spec.api_version.default)


def provider_routes(
    name: str, base: int = 0, *, auth_reply: str = "fake-token", v2_only: bool = True
) -> list[dict]:
    """Every document and the probe of a provider, served at one base URL."""
    spec = registry.get_spec(name)
    url = spec.base_urls[base]
    header = spec.auth.apply_header if spec.auth and v2_only else ""
    routes = []
    if spec.auth:
        routes.append(
            route(spec.auth.method, _http.join_url(url, spec.auth.path), ok(auth_reply))
        )
    for doc_name, doc in spec.documents.items():
        path = versioned(spec, doc.path)
        for param, target in doc.params.items():
            path = path.replace("{" + param + "}", read(name, target).strip())
        routes.append(
            route(
                "GET",
                _http.join_url(url, path),
                ok(read(name, doc_name)),
                require=header,
            )
        )
    probe = _http.join_url(url, spec.probes[0].path)
    if not any(r["url"] == probe for r in routes):
        routes.append(route("GET", probe, ok("probe"), require=header))
    return routes


def scenario(name: str, routes: list[dict]) -> str:
    """Register a scenario and return its name."""
    SCENARIOS[name] = routes
    return name


class FakeOpener:
    """The Python side of ``nettest.Scenario``, with the rules of ``FakeImds``."""

    def __init__(self, routes: list[dict]) -> None:
        """Index the routes by method and URL."""
        self.routes = {(r["method"], r["url"]): r for r in routes}
        self.position: dict[tuple[str, str], int] = {}

    def open(self, req, timeout=None):
        """Answer a request like the opener that ``_http`` uses."""
        key = (req.get_method(), req.full_url)
        found = self.routes.get(key)
        if found is None or not found["outcomes"]:
            raise urllib.error.URLError(f"unreachable: {key}")
        index = self.position.get(key, 0)
        self.position[key] = index + 1
        outcome = found["outcomes"][min(index, len(found["outcomes"]) - 1)]
        required = found["require_header"]
        if required and required.lower() not in {
            k.lower() for k, _ in req.header_items()
        }:
            raise urllib.error.HTTPError(
                req.full_url, 401, "Unauthorized", {}, io.BytesIO(b"")
            )
        if outcome.get("error") == "unreachable":
            raise urllib.error.URLError("unreachable")
        if outcome.get("error") == "timeout":
            raise urllib.error.URLError(TimeoutError("timed out"))
        if outcome["status"] >= 400:  # noqa: PLR2004
            raise urllib.error.HTTPError(
                req.full_url, outcome["status"], "error", {}, io.BytesIO(b"")
            )
        return _Response(outcome["body"].encode(), outcome["status"])


class _Response:
    def __init__(self, body: bytes, status: int) -> None:
        self._body = body
        self.status = status

    def read(self) -> bytes:
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *exc) -> bool:
        return False


def normalize(text: str) -> str:
    """Cut off the parts of the standard error that differ by library."""
    for rule in NORMALIZE:
        text = re.sub(rule["pattern"], rule["replace"], text, flags=re.MULTILINE)
    return text


def run(
    args: list[str],
    *,
    scenario_name: str = "",
    env: dict | None = None,
    columns: int = 80,
    dmi: dict | None = None,
) -> dict:
    """Run the Python tool once and record the case."""
    env = dict(env or {})
    saved = {
        k: os.environ.get(k)
        for k in ("COLUMNS", "DMI_DIR_PATH", "CLOUD_METADATA_PROVIDER", "PATH")
    }
    with (
        tempfile.TemporaryDirectory() as dmi_dir,
        tempfile.TemporaryDirectory() as empty_path,
    ):
        for name, content in (dmi or {}).items():
            (Path(dmi_dir) / name).write_text(content)
        os.environ["COLUMNS"] = str(columns)
        os.environ["DMI_DIR_PATH"] = (
            dmi_dir if dmi is not None else "/nonexistent-dmi-dir"
        )
        os.environ["PATH"] = empty_path  # no dmidecode
        os.environ.pop("CLOUD_METADATA_PROVIDER", None)
        os.environ.update(env)
        engine.clear_cache()
        detect.clear_cache()
        _http._OPENER = FakeOpener(SCENARIOS.get(scenario_name, []))
        out, err = io.StringIO(), io.StringIO()
        code = 0
        # The tool logs warnings without configuring logging, so they reach
        # stderr through the last-resort handler, which only runs if the root
        # logger has no handlers. A caller such as pytest may have added some.
        root = logging.getLogger()
        handlers = root.handlers[:]
        root.handlers.clear()
        try:
            with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
                try:
                    code = cli.main(args)
                except SystemExit as exit_:
                    code = exit_.code if isinstance(exit_.code, int) else 1
        finally:
            root.handlers[:] = handlers
        for key, value in saved.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
    case = {
        "args": args,
        "scenario": scenario_name,
        "env": env,
        "columns": columns,
        "dmi": dmi,
        "rc": code,
        "stdout": out.getvalue(),
        "stderr": normalize(err.getvalue()),
    }
    CASES.append(case)
    return case


OFFLINE = [
    "keys --provider google", "keys --provider amazon", "keys --provider microsoft",
    "keys --provider oracle", "keys --provider alibaba", "keys --prov google",
    "keys --provider=google", "keys --provider google --timeout 3",
    "get nokey --provider google", "get private-ipv6 --provider alibaba",
    "get public-ipv4 --provider oracle", "get --provider nope instance-id",
    "query x --provider nope", "raw --provider nope", "keys --provider nope",
    "keys --provider ''", "get", "query", "frobnicate", "''", "get a b --provider google",
    "get --timeout abc x", "get --timeout 0 x", "get --timeout -1 x", "get --timeout nan x",
    "get --timeout", "get --timeout --provider google x", "get --bogus x", "--bogus",
    "--bogus get x", "keys --document x --provider google", "raw --document", "get x -z",
    "get -- -weird --provider google", "get -- x --provider google",
    "get --provider google -- x", "get x -- --provider google", "keys -- --provider google",
    "keys --provider google --", "get -- --provider google",
    "get --provider google -- -weird", "query -- -1 --provider nope",
    "query -1 --provider nope", "get -1 --provider nope", "-h", "--help", "--he", "get -h",
    "get --help", "provider -h", "keys -h", "query -h", "raw -h", "query -h --provider x",
    "get -h x", "keys foo -- bar", "keys -- foo", "keys --timeout 3 -- --provider google",
    "get a -- b", "get -- a b", "query --d", "query --t 1",
    "keys --provider google extra --bogus more", "get --timeout 1_0 x --provider nope",
    "get --timeout 0x10 x --provider nope", "get --timeout ' 5 ' x --provider nope",
    "get --timeout 1e-300 x --provider nope", "get --timeout inf x --provider nope",
    "get --timeout=-5 x", "get --provider=google --provider=amazon x", "get --p google x",
    "get x --provider google --provider nope", "query -", "get -", "query --document",
    "keys --timeout=", "keys --provider= ", "get --timeout 3 --provider google nokey extra",
    "identity -h", "identity --help", "identity", "identity --provider google",
    "identity token --param", "identity token --param audience --provider google",
    "identity token --param =x --provider google", "identity token --param= --provider google",
    "identity a b --provider google", "identity token --provider nope",
    "identity token --provider google", "identity nope --provider google",
    "identity token --provider google --param bogus=1",
    "identity token --provider google --param audience=",
    "identity token --provider google --param audience=a --param audience=b",
    "identity token --provider google --param audience=a --param format=tiny",
    "identity token --provider google --param audience=a --param licenses=true",
    "identity token --provider google --param audience=a --param audience=",
    "identity token --provider google --param x=1 --param y=2",
    "identity pkcs7 --provider amazon --param x=1", "identity x --provider amazon",
    "identity document --provider oracle", "identity document --provider alibaba",
    "identity --provider oracle", "identity attested --provider microsoft --param nonce=",
    "identity attested --provider microsoft --param audience=a",
    "identity token --provider google --param audience=a --bogus",
    "identity --param a=b token --provider nope", "identity token --para a=b --provider nope",
    "identity token --timeout 0 --provider google", "identity -- token --provider google",
    "identity token -- --provider google", "keys --param a=b --provider google",
    "get x --param a=b",
    "fetch -h", "fetch --help", "fetch", "fetch --provider google", "fetch /a b --provider google",
    "fetch a --provider google", "fetch '' --provider google", "fetch '/a b' --provider google",
    "fetch /a --provider nope", "fetch /a --timeout 0 --provider google", "fetch /a --bogus",
    "fetch --param a=b /a", "fetch -- /a --provider google", "fetch /a -- --provider google",
    "fetch /a --provider oracle", "fetch /\u00e9 --provider google", "fetch /a\tb --provider google",
    "fetch -1 --provider google", "fetch /a --prov nope",
    "versions -h", "versions --help", "versions --provider nope", "versions --provider oracle",
    "versions --provider alibaba", "versions --provider google --api-version v1",
    "versions --provider google --format yaml", "versions extra --provider google",
    "get instance-id --provider oracle --api-version v1", "get instance-id --provider alibaba --api-version v1",
    "get instance-id --provider google --api-version a/b", "get instance-id --provider google --api-version ''",
    "get instance-id --provider google --api-version=", "get instance-id --provider google --api-version",
    "get instance-id --provider google --api-version a?b", "get instance-id --provider google --api-version 'a b'",
    "get instance-id --provider google --api-version ../x", "get instance-id --provider google --api-version a%41",
    "get instance-id --provider google --api-version -1", "get x --api-version v1 --provider nope",
    "get --api v1 x --provider nope", "query id --api-version a/b --provider google",
    "raw --api-version a/b --provider google", "identity token --api-version a/b --provider google --param audience=a",
    "identity token --api-version v1 --provider oracle", "fetch /a --api-version v1",
    "keys --api-version v1 --provider google", "provider --api-version v1", "provider --format json",
    "get zone --format yaml", "get zone --format", "get zone --format ''", "get zone --format TEXT",
    "get zone --format=xml --provider nope", "get zone --for json --provider nope",
    "query x --format xml", "query x --format yaml", "raw --format xml", "raw --format ''",
    "keys --format xml --provider google", "keys --format json --provider google",
    "keys --format text --provider alibaba", "keys --format xml --provider oracle",
    "fetch /a --format yaml", "identity token --format yaml", "versions --format xml --provider nope",
]  # fmt: skip

WIDTHS = [(["-h"], [60, 40, 25, 11]), (["get", "-h"], [60, 40, 25]),
          (["query", "-h"], [100, 60, 40, 30, 20]), (["raw", "-h"], [100, 60, 40]),
          (["provider", "-h"], [60, 40, 30]), (["keys", "-h"], [40, 30]),
          (["query"], [100, 60, 40, 30, 20]), (["raw", "--document"], [60, 40, 25]),
          (["identity", "-h"], [100, 60, 40, 30, 20]), (["identity"], [100, 60, 40]),
          (["identity", "token", "--param"], [60, 30]),
          (["fetch", "-h"], [100, 60, 40, 30, 20]), (["fetch"], [100, 60, 40]),
          (["versions", "-h"], [100, 60, 40, 30]), (["get", "--format", "x"], [60, 30]),
          (["--bogus"], [30, 20]), (["frobnicate"], [60, 30]), ([], [40])]  # fmt: skip


def offline_cases() -> None:
    """Command lines that never reach a metadata service."""
    for line in OFFLINE:
        import shlex  # noqa: PLC0415

        run(shlex.split(line))
    for args, widths in WIDTHS:
        for width in widths:
            run(args, columns=width)


QUERIES = {
    "google": [
        ("networkInterfaces[0]", None),
        ("keys(@)", None),
        ("basename(machineType)", None),
        ("networkInterfaces[0].ipv6s", None),
        ("id", None),
        ("to_string(id)", None),
        ("type(id)", None),
        ("length(networkInterfaces)", None),
        ("networkInterfaces[*].ip", None),
        ("@", None),
        ("zone", None),
        ("strip_zone_suffix(basename(zone))", None),
        ('merge(@, `{"x": 1}`)', None),
        ("first_ipv6(networkInterfaces[0].ipv6s)", None),
        ("missing", None),
        ("networkInterfaces[0].accessConfigs[0]", None),
        ("x[", None),
        ("id", "nope"),
        ("values(networkInterfaces[0])", None),
    ],
    "amazon": [
        ("instanceId", None),
        ("keys(@)", None),
        ("region", "identity"),
        ("length(@)", "hostname"),
        ("@", "local-ipv4"),
        ("to_string(@)", "identity"),
    ],
    "microsoft": [
        ("compute", None),
        ("compute.tagsList[*].name", None),
        ("network.interface[0].ipv4", None),
        ("compute.vmId", "instance"),
    ],
    "oracle": [
        ("[0].ipv6Addresses", "vnics"),
        ("[*].privateIp", "vnics"),
        ("@", "vnics"),
        ("shape", None),
        ("length(@)", "vnics"),
    ],
    "alibaba": [
        ("length(@)", "hostname"),
        ("first_ipv6(@)", "ipv6s"),
        ("@", "mac"),
    ],
}


def provider_cases() -> None:
    """Every key, document and some queries of every provider."""
    for name, documents in DOCUMENTS.items():
        scenario_name = scenario(name, provider_routes(name))
        run(["keys", "--provider", name])
        for key in STANDARD_KEYS:
            run(["get", key, "--provider", name], scenario_name=scenario_name)
        run(["raw", "--provider", name], scenario_name=scenario_name)
        for document in documents:
            run(
                ["raw", "--provider", name, "--document", document],
                scenario_name=scenario_name,
            )
        for expression, document in QUERIES[name]:
            extra = ["--document", document] if document else []
            run(
                ["query", expression, "--provider", name, *extra],
                scenario_name=scenario_name,
            )
        run(
            ["raw", "--provider", name, "--document", "nope"],
            scenario_name=scenario_name,
        )


def variant_cases() -> None:
    """Failures, fallbacks and the other ways a service can behave."""
    amazon = registry.get_spec("amazon")
    v4, v6 = amazon.base_urls
    token = _http.join_url(v4, amazon.auth.path)
    plain = [
        r for r in provider_routes("amazon", v2_only=False) if r["method"] == "GET"
    ]
    for r in plain:
        r["require_header"] = ""
    imdsv1 = scenario("amazon-imdsv1", [route("PUT", token, ok("", 405)), *plain])
    for key in ("instance-id", "region", "hostname"):
        run(["get", key, "--provider", "amazon"], scenario_name=imdsv1)
    gets = [{**r, "require_header": "X-aws-ec2-metadata-token"} for r in plain]
    # A container behind a hop limit of 1 never gets the token response, on
    # either address, and then the plain request is rejected.
    hop = [
        route("PUT", t, {"error": "timeout"})
        for t in (token, _http.join_url(v6, amazon.auth.path))
    ]
    hoplimit = scenario("amazon-hoplimit", hop + gets)
    run(["get", "instance-id", "--provider", "amazon"], scenario_name=hoplimit)
    run(["get", "hostname", "--provider", "amazon"], scenario_name=hoplimit)
    # Python looks at the last error only: a refusal after a timeout is no timeout.
    last = scenario(
        "amazon-hoplimit-last-refused",
        [route("PUT", token, {"error": "timeout"}), *gets],
    )
    run(["get", "instance-id", "--provider", "amazon"], scenario_name=last)
    # A token request that fails without a timeout gives no hint.
    refused = scenario("amazon-token-403", [route("PUT", token, ok("", 403)), *gets])
    run(["get", "instance-id", "--provider", "amazon"], scenario_name=refused)
    blank = scenario("amazon-blank-token", [route("PUT", token, ok(" \n")), *plain])
    run(["get", "instance-id", "--provider", "amazon"], scenario_name=blank)
    second = [route("PUT", _http.join_url(v6, amazon.auth.path), ok("tok"))]
    for r in provider_routes("amazon", base=1):
        if r["method"] == "GET":
            second.append(r)
    run(
        ["get", "region", "--provider", "amazon"],
        scenario_name=scenario("amazon-ipv6-only", second),
    )

    for name, base in (
        ("google", 1),
        ("google", 2),
        ("google", 3),
        ("microsoft", 1),
        ("oracle", 1),
    ):
        fallback = scenario(f"{name}-base{base}", provider_routes(name, base=base))
        run(["get", "instance-id", "--provider", name], scenario_name=fallback)
        run(["get", "region", "--provider", name], scenario_name=fallback)
        run(["get", "ipv6", "--provider", name], scenario_name=fallback)

    google = registry.get_spec("google")
    doc = _http.join_url(
        google.base_urls[0], versioned(google, google.documents["instance"].path)
    )
    for label, outcome in (
        ("404", ok("", 404)),
        ("500", ok("", 500)),
        ("503", ok("", 503)),
        ("badjson", ok("{nope")),
        ("html", ok("<html>")),
        ("empty", ok("")),
        ("down", {"error": "unreachable"}),
        ("timeout", {"error": "timeout"}),
        (
            "ints",
            ok(
                '{"id": 12345678901234567890, "zone": "projects/1/zones/us-central1-a", "hostname": "h"}'
            ),
        ),
        (
            "empties",
            ok(
                '{"id": "", "hostname": "  ", "image": [], "zone": {}, "machineType": null}'
            ),
        ),
        (
            "numbers",
            ok(
                '{"id": 0, "hostname": false, "image": 1.50, "zone": 2.0, "machineType": [1, "a"]}'
            ),
        ),
        ("spaces", ok('{"id": "  7  ", "hostname": "\\u00e9\\n"}')),
    ):
        name = scenario(f"google-{label}", [route("GET", doc, outcome)])
        for key in (
            "instance-id",
            "hostname",
            "image-id",
            "zone",
            "instance-type",
            "region",
        ):
            run(["get", key, "--provider", "google"], scenario_name=name)
        run(["raw", "--provider", "google"], scenario_name=name)
        # query prints a float with no fraction as an integer; see DESIGN.md.
        if label != "numbers":
            run(["query", "@", "--provider", "google"], scenario_name=name)

    alibaba = scenario(
        "alibaba-no-mac",
        [r for r in provider_routes("alibaba") if "/mac" not in r["url"]],
    )
    run(["get", "ipv6", "--provider", "alibaba"], scenario_name=alibaba)
    run(["get", "hostname", "--provider", "alibaba"], scenario_name=alibaba)
    weird = provider_routes("alibaba")
    for r in weird:
        if r["url"].endswith("/mac"):
            r["outcomes"] = [ok("aa:bb/../cc dd?x=1")]
        if "/macs/" in r["url"]:
            r["url"] = r["url"].replace(
                "00:16:3e:12:34:56", "aa%3Abb%2F..%2Fcc%20dd%3Fx%3D1"
            )
    run(
        ["get", "ipv6", "--provider", "alibaba"],
        scenario_name=scenario("alibaba-weird-mac", weird),
    )

    run(
        ["get", "hostname", "--provider", "google", "--timeout", "0.5"],
        scenario_name="google-down",
    )


def identity_url(provider: str, name: str, query: str, base: int = 0) -> str:
    """The URL of an identity request, built from the provider data."""
    spec = registry.get_spec(provider)
    path = versioned(spec, spec.identities[name].path)
    if query:
        path += ("&" if "?" in path else "?") + query
    return _http.join_url(spec.base_urls[base], path)


def identity_cases() -> None:
    """Identity requests: the query string, the token flow and the failures."""
    audience = "https://example.com/a b&c=d\u00e9~_.-"
    quoted = urllib.parse.quote(audience, safe="")
    google_url = identity_url
    cases = {
        "default-format": (
            f"audience={quoted}&format=standard&licenses=FALSE",
            ok("jwt\n"),
        ),
        "full": (f"audience={quoted}&format=full&licenses=TRUE", ok(" full.jwt ")),
    }
    for label, (query, outcome) in cases.items():
        name = scenario(
            f"identity-google-{label}",
            [route("GET", google_url("google", "token", query), outcome)],
        )
        args = [
            "identity",
            "token",
            "--provider",
            "google",
            "--param",
            f"audience={audience}",
        ]
        if label == "full":
            args += ["--param", "format=full", "--param", "licenses=TRUE"]
        run(args, scenario_name=name)
    # A parameter given in another order is still sent in the declared order.
    name = scenario(
        "identity-google-order",
        [
            route(
                "GET",
                google_url("google", "token", "audience=a&format=full&licenses=TRUE"),
                ok("jwt"),
            )
        ],
    )
    run(
        [
            "identity",
            "token",
            "--provider",
            "google",
            "--param",
            "licenses=TRUE",
            "--param",
            "format=full",
            "--param",
            "audience=a",
        ],
        scenario_name=name,
    )
    query = "audience=a&format=standard&licenses=FALSE"
    url = google_url("google", "token", query)
    for label, outcome in (
        ("404", ok("", 404)),
        ("403", ok("", 403)),
        ("500", ok("", 500)),
        ("empty", ok(" \n")),
        ("down", {"error": "unreachable"}),
        ("timeout", {"error": "timeout"}),
    ):
        name = scenario(f"identity-google-{label}", [route("GET", url, outcome)])
        run(
            ["identity", "token", "--provider", "google", "--param", "audience=a"],
            scenario_name=name,
        )
    # The second base URL answers when the first one is down.
    second = google_url("google", "token", query, base=1)
    name = scenario("identity-google-base1", [route("GET", second, ok("jwt"))])
    run(
        ["identity", "token", "--provider", "google", "--param", "audience=a"],
        scenario_name=name,
    )
    run(
        ["identity", "token", "--provider", "google", "--param", "audience=a"],
        scenario_name="",
    )

    amazon = registry.get_spec("amazon")
    base = amazon.base_urls[0]
    routes = [route("PUT", _http.join_url(base, amazon.auth.path), ok("fake-token"))]
    for ident in amazon.identities:
        routes.append(
            route(
                "GET",
                identity_url("amazon", ident, ""),
                ok(f"{ident}-data\n"),
                require=amazon.auth.apply_header,
            )
        )
    name = scenario("identity-amazon", routes)
    for ident in amazon.identities:
        run(["identity", ident, "--provider", "amazon"], scenario_name=name)
    # IMDSv1: the token request fails and the plain request is used.
    plain = [route("PUT", _http.join_url(base, amazon.auth.path), ok("", 405))]
    plain += [{**r, "require_header": ""} for r in routes[1:]]
    run(
        ["identity", "pkcs7", "--provider", "amazon"],
        scenario_name=scenario("identity-amazon-imdsv1", plain),
    )

    body = '{"encoding": "pkcs7", "signature": "MII"}'
    name = scenario(
        "identity-microsoft",
        [
            route("GET", identity_url("microsoft", "attested", ""), ok(body)),
            route(
                "GET",
                identity_url("microsoft", "attested", "nonce=1234567890"),
                ok(body + "\n"),
            ),
        ],
    )
    run(["identity", "attested", "--provider", "microsoft"], scenario_name=name)
    run(
        [
            "identity",
            "attested",
            "--provider",
            "microsoft",
            "--param",
            "nonce=1234567890",
        ],
        scenario_name=name,
    )
    # Detection picks the provider and the identity still works.
    run(
        ["identity", "token", "--param", "audience=a"],
        scenario_name=scenario(
            "identity-google-detected",
            [
                route(
                    "GET",
                    _http.join_url(
                        registry.get_spec("google").base_urls[0],
                        registry.get_spec("google").probes[0].path,
                    ),
                    ok("probe"),
                ),
                route("GET", url, ok("jwt")),
            ],
        ),
        dmi={"product_name": "Google Compute Engine\n"},
    )


def fetch_cases() -> None:
    """Fetching one path: the body, the query string, the token flow, failures."""
    google = registry.get_spec("google")
    disks = "/computeMetadata/v1/instance/disks/"
    listing = _http.join_url(google.base_urls[0], disks)
    args = ["fetch", disks, "--provider", "google"]
    for label, outcome in (
        ("listing", ok("0/\n1/\n\n")),
        ("empty", ok("")),
        ("blank", ok(" \n")),
        ("404", ok("", 404)),
        ("400", ok("", 400)),
        ("403", ok("", 403)),
        ("500", ok("", 500)),
        ("down", {"error": "unreachable"}),
        ("timeout", {"error": "timeout"}),
    ):
        name = scenario(f"fetch-google-{label}", [route("GET", listing, outcome)])
        run(args, scenario_name=name)
    run(args, scenario_name="")
    # Every base URL is tried in order: the IPv4, native IPv6 and mapped IPv6 ones.
    for base in (1, 2, 3):
        url = _http.join_url(google.base_urls[base], disks)
        name = scenario(f"fetch-google-base{base}", [route("GET", url, ok("0/"))])
        run(args, scenario_name=name)
    query = "/computeMetadata/v1/instance/disks/?recursive=true&alt=text"
    name = scenario(
        "fetch-google-query",
        [route("GET", _http.join_url(google.base_urls[0], query), ok("0/index 0\n"))],
    )
    run(["fetch", query, "--provider", "google"], scenario_name=name)
    run(["fetch", disks, "--provider", "google"], scenario_name=name)
    # The project keys read the project document, not the instance document.
    project = scenario("project", provider_routes("google"))
    run(["get", "project-id", "--provider", "google"], scenario_name=project)
    run(["get", "numeric-project-id", "--provider", "google"], scenario_name=project)
    run(["raw", "--provider", "google", "--document", "project"], scenario_name=project)
    run(
        ["query", "attributes", "--provider", "google", "--document", "project"],
        scenario_name=project,
    )

    amazon = registry.get_spec("amazon")
    base = amazon.base_urls[0]
    path = "/latest/meta-data/instance-id"
    routes = [
        route("PUT", _http.join_url(base, amazon.auth.path), ok("fake-token")),
        route(
            "GET",
            _http.join_url(base, path),
            ok("i-1\n"),
            require=amazon.auth.apply_header,
        ),
    ]
    name = scenario("fetch-amazon", routes)
    run(["fetch", path, "--provider", "amazon"], scenario_name=name)
    plain = [route("PUT", _http.join_url(base, amazon.auth.path), ok("", 405))]
    plain.append({**routes[1], "require_header": ""})
    run(
        ["fetch", path, "--provider", "amazon"],
        scenario_name=scenario("fetch-amazon-imdsv1", plain),
    )
    run(
        ["fetch", path],
        scenario_name=scenario(
            "fetch-detected",
            [
                route(
                    "GET",
                    _http.join_url(google.base_urls[0], google.probes[0].path),
                    ok("probe"),
                ),
                route("GET", _http.join_url(google.base_urls[0], path), ok("x")),
            ],
        ),
        dmi={"product_name": "Google Compute Engine\n"},
    )


def api_version_cases() -> None:
    """API versions: the version in paths, the listings and the failures."""
    host = registry.get_spec("google").base_urls[0]
    amazon = registry.get_spec("amazon")
    aws = amazon.base_urls[0]
    azure = registry.get_spec("microsoft").base_urls[0]
    token = route("PUT", _http.join_url(aws, amazon.auth.path), ok("fake-token"))
    header = amazon.auth.apply_header

    def google_url(path: str) -> str:
        return _http.join_url(host, path)

    identity_query = "audience=a&format=standard&licenses=FALSE"
    name = scenario(
        "version-google",
        [
            route(
                "GET",
                google_url("/computeMetadata/beta/project/?recursive=true"),
                ok('{"projectId": "beta-project"}'),
            ),
            route(
                "GET",
                google_url("/computeMetadata/beta/instance/?recursive=true"),
                ok('{"id": 5, "name": "n"}'),
            ),
            route(
                "GET",
                google_url(
                    f"/computeMetadata/beta/instance/service-accounts/default/identity?{identity_query}"
                ),
                ok("beta.jwt"),
            ),
            route("GET", google_url("/computeMetadata"), ok("v1/\n beta/\n\n")),
        ],
    )
    for args in (
        ["get", "project-id", "--api-version", "beta"],
        ["get", "project-id"],
        ["get", "instance-id", "--api-version=beta"],
        ["query", "name", "--api-version", "beta"],
        ["raw", "--api-version", "beta"],
        ["identity", "token", "--api-version", "beta", "--param", "audience=a"],
        ["get", "project-id", "--api-version", "v1"],
        ["get", "project-id", "--api-version", "BETA"],
        ["versions"],
        ["versions", "--format", "json"],
        ["versions", "--format", "xml"],
    ):
        run([*args, "--provider", "google"], scenario_name=name)

    name = scenario(
        "version-amazon",
        [
            token,
            route(
                "GET",
                _http.join_url(aws, "/2021-07-15/meta-data/hostname"),
                ok("host-1\n"),
                require=header,
            ),
            route(
                "GET",
                _http.join_url(aws, "/2021-07-15/dynamic/instance-identity/pkcs7"),
                ok("MII"),
                require=header,
            ),
            route(
                "GET",
                _http.join_url(aws, "/"),
                ok("1.0\n2021-07-15\nlatest\n"),
                require=header,
            ),
        ],
    )
    run(
        ["get", "hostname", "--provider", "amazon", "--api-version", "2021-07-15"],
        scenario_name=name,
    )
    run(
        ["identity", "pkcs7", "--provider", "amazon", "--api-version", "2021-07-15"],
        scenario_name=name,
    )
    run(["versions", "--provider", "amazon"], scenario_name=name)

    listing = _http.join_url(azure, "/metadata/versions")
    body = '{"apiVersions": ["2017-03-01", "2021-02-01", "2025-04-07"]}'
    name = scenario(
        "version-microsoft",
        [
            route(
                "GET",
                _http.join_url(azure, "/metadata/instance?api-version=2021-02-01"),
                ok('{"compute": {"vmId": "vm-1", "name": "old"}}'),
            ),
            route(
                "GET",
                _http.join_url(
                    azure,
                    "/metadata/attested/document?api-version=2020-09-01&nonce=1234567890",
                ),
                ok('{"signature": "MII"}'),
            ),
            route("GET", listing, ok(body)),
        ],
    )
    run(
        [
            "query",
            "compute.vmId",
            "--provider",
            "microsoft",
            "--api-version",
            "2021-02-01",
        ],
        scenario_name=name,
    )
    run(
        [
            "identity",
            "attested",
            "--provider",
            "microsoft",
            "--api-version",
            "2020-09-01",
            "--param",
            "nonce=1234567890",
        ],
        scenario_name=name,
    )
    run(["versions", "--provider", "microsoft"], scenario_name=name)
    run(["versions", "--provider", "microsoft", "--format", "json"], scenario_name=name)

    for label, outcome in (
        ("404", ok("", 404)),
        ("500", ok("", 500)),
        ("badjson", ok("<html>")),
        ("nofield", ok('{"other": []}')),
        ("notlist", ok('{"apiVersions": "x"}')),
        ("notstrings", ok('{"apiVersions": [1, 2]}')),
        ("array", ok("[]")),
        ("empty", ok('{"apiVersions": []}')),
        ("down", {"error": "unreachable"}),
        ("timeout", {"error": "timeout"}),
    ):
        name = scenario(f"version-microsoft-{label}", [route("GET", listing, outcome)])
        run(["versions", "--provider", "microsoft"], scenario_name=name)
    name = scenario(
        "version-microsoft-empty", [route("GET", listing, ok('{"apiVersions": []}'))]
    )
    run(["versions", "--provider", "microsoft", "--format", "json"], scenario_name=name)
    run(["versions", "--provider", "microsoft", "--format", "xml"], scenario_name=name)
    google_listing = google_url("/computeMetadata")
    for label, outcome in (
        ("404", ok("", 404)),
        ("blank", ok(" \n/\n")),
        ("slashes", ok("v1/\r\n beta /\n")),
    ):
        name = scenario(
            f"version-google-{label}", [route("GET", google_listing, outcome)]
        )
        run(["versions", "--provider", "google"], scenario_name=name)
    name = scenario("version-google-blank", [route("GET", google_listing, ok(""))])
    run(["versions", "--provider", "google", "--format", "json"], scenario_name=name)
    # Detection picks the provider, and the version is still used.
    probe = registry.get_spec("google").probes[0].path
    run(
        ["get", "project-id", "--api-version", "beta"],
        scenario_name=scenario(
            "version-detected",
            [
                route("GET", google_url(probe), ok("probe")),
                route(
                    "GET",
                    google_url("/computeMetadata/beta/project/?recursive=true"),
                    ok('{"projectId": "p"}'),
                ),
            ],
        ),
        dmi={"product_name": "Google Compute Engine\n"},
    )


def format_cases() -> None:
    """The output formats of every command."""
    tricky = '{"id": 7, "name": "a&b <c> \\"q\\" \\u00e9 \\n x", "hostname": "h&<>", "tags": ["a", "b"]}'
    host = registry.get_spec("google").base_urls[0]
    instance = _http.join_url(host, "/computeMetadata/v1/instance/?recursive=true")
    name = scenario(
        "format-google",
        [
            *provider_routes("google"),
            route(
                "GET",
                _http.join_url(host, "/computeMetadata/v1/instance/disks/"),
                ok("0/\n1/&\n"),
            ),
            route(
                "GET",
                _http.join_url(host, "/computeMetadata/v1/instance/?alt=text"),
                ok(""),
            ),
        ],
    )
    tricky_name = scenario("format-tricky", [route("GET", instance, ok(tricky))])
    for fmt in ("text", "json", "xml"):
        run(
            ["get", "zone", "--provider", "google", "--format", fmt], scenario_name=name
        )
        run(
            ["get", "project-id", "--provider", "google", "--format", fmt],
            scenario_name=name,
        )
        run(["keys", "--provider", "google", "--format", fmt])
        run(["keys", "--provider", "amazon", "--format", fmt])
        for path in (
            "/computeMetadata/v1/instance/disks/",
            "/computeMetadata/v1/instance/?alt=text",
        ):
            run(
                ["fetch", path, "--provider", "google", "--format", fmt],
                scenario_name=name,
            )
        run(
            ["get", "hostname", "--provider", "google", "--format", fmt],
            scenario_name=tricky_name,
        )
        run(
            [
                "fetch",
                "/computeMetadata/v1/instance/?recursive=true",
                "--provider",
                "google",
                "--format",
                fmt,
            ],
            scenario_name=tricky_name,
        )
    for fmt in ("text", "json"):
        for expression in ("id", "name", "tags", "@", "missing", "to_string(id)"):
            run(
                ["query", expression, "--provider", "google", "--format", fmt],
                scenario_name=tricky_name,
            )
        run(["raw", "--provider", "google", "--format", fmt], scenario_name=tricky_name)
        run(
            ["raw", "--provider", "google", "--format", fmt, "--document", "project"],
            scenario_name=name,
        )
    amazon = registry.get_spec("amazon")
    base = amazon.base_urls[0]
    header = amazon.auth.apply_header
    name = scenario(
        "format-amazon",
        [
            route("PUT", _http.join_url(base, amazon.auth.path), ok("fake-token")),
            route(
                "GET",
                identity_url("amazon", "pkcs7", ""),
                ok("MII+/=\n"),
                require=header,
            ),
            route(
                "GET",
                _http.join_url(base, "/latest/meta-data/hostname"),
                ok("h-1"),
                require=header,
            ),
        ],
    )
    for fmt in ("text", "json", "xml"):
        run(
            ["identity", "pkcs7", "--provider", "amazon", "--format", fmt],
            scenario_name=name,
        )
    for fmt in ("text", "json"):
        run(
            ["raw", "--provider", "amazon", "--document", "hostname", "--format", fmt],
            scenario_name=name,
        )
        run(
            [
                "query",
                "@",
                "--provider",
                "amazon",
                "--document",
                "hostname",
                "--format",
                fmt,
            ],
            scenario_name=name,
        )
    # A failure is reported the same way with every format.
    for fmt in ("json", "xml"):
        run(["get", "zone", "--provider", "google", "--format", fmt], scenario_name="")
        run(["get", "nokey", "--provider", "google", "--format", fmt])
        run(["identity", "token", "--provider", "google", "--format", fmt])


def detection_cases() -> None:
    """Detection from DMI, from probes, and from the override."""
    both = scenario("all-providers", [r for n in DOCUMENTS for r in provider_routes(n)])
    only = lambda n: scenario(f"only-{n}", provider_routes(n))  # noqa: E731
    run(["provider"], scenario_name=both, dmi={"sys_vendor": "Amazon EC2\n"})
    run(
        ["provider"],
        scenario_name=both,
        dmi={"product_name": "Google Compute Engine\n"},
    )
    run(
        ["provider"], scenario_name=both, dmi={"chassis_asset_tag": "OracleCloud.com\n"}
    )
    run(["provider"], scenario_name=both, dmi={"sys_vendor": "Microsoft Corporation\n"})
    run(["provider"], scenario_name=both, dmi={"sys_vendor": "Alibaba Cloud\n"})
    run(["provider"], scenario_name=both, dmi={"sys_vendor": "unknown\n"})
    run(["provider"], scenario_name="", dmi={"product_name": "Google Compute Engine\n"})
    run(["provider"], scenario_name="", dmi={"sys_vendor": "Amazon EC2\n"})
    for name in DOCUMENTS:
        run(["provider"], scenario_name=only(name), dmi={})
        run(["get", "instance-id"], scenario_name=only(name), dmi={})
        run(["keys"], scenario_name=only(name), dmi={})
    run(["provider"], scenario_name="", dmi={})
    run(["get", "instance-id"], scenario_name="", dmi={})
    run(["keys"], scenario_name="", dmi={})
    run(["raw"], scenario_name="", dmi={})
    run(["provider"], scenario_name="", env={"CLOUD_METADATA_PROVIDER": "oracle"})
    run(["provider"], scenario_name="", env={"CLOUD_METADATA_PROVIDER": "nope"})
    run(["provider"], scenario_name="", env={"CLOUD_METADATA_PROVIDER": ""}, dmi={})
    run(["keys"], scenario_name="", env={"CLOUD_METADATA_PROVIDER": "alibaba"})
    run(
        ["get", "region"],
        scenario_name=only("google"),
        env={"CLOUD_METADATA_PROVIDER": "google"},
    )
    run(
        ["get", "region", "--provider", "amazon"],
        scenario_name=only("google"),
        env={"CLOUD_METADATA_PROVIDER": "google"},
    )
    run(
        ["get", "region", "--provider", "google"],
        scenario_name=only("google"),
        env={"CLOUD_METADATA_PROVIDER": "nope"},
    )
    run(["provider", "--timeout", "0.3"], scenario_name="", dmi={})
    run(["provider"], scenario_name=only("google"), dmi={"sys_vendor": "\u00e9\u00e9"})
    # DMI with the wrong provider's name still picks the DMI provider.
    run(["provider"], scenario_name=only("google"), dmi={"sys_vendor": "Amazon EC2"})


def build() -> str:
    """Return the text of the corpus file."""
    CASES.clear()
    SCENARIOS.clear()
    offline_cases()
    provider_cases()
    variant_cases()
    identity_cases()
    fetch_cases()
    api_version_cases()
    format_cases()
    detection_cases()
    corpus = {
        # argparse lays out usage and help differently from one minor version to
        # the next, so the corpus is only valid for the one that wrote it.
        "python": "{}.{}".format(*sys.version_info[:2]),
        "normalize": NORMALIZE,
        "scenarios": SCENARIOS,
        "cases": CASES,
    }
    return json.dumps(corpus, indent=0, sort_keys=True, ensure_ascii=True) + "\n"


def main() -> None:
    """Write the corpus file."""
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(build())
    print(f"wrote {OUT} ({OUT.stat().st_size} bytes): {len(CASES)} cases")


if __name__ == "__main__":
    main()
