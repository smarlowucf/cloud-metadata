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

"""Write the expected results of the custom JMESPath functions.

Run from the repository root:

    poetry run python go/scripts/gen_functions_corpus.py

The Go tests in ``go/internal/functions`` read the result. Each case is an
expression, its input and what the Python implementation returned, or that it
raised. The output is deterministic, so a changed file means a changed
behaviour. The cases are the provider expressions run against the test
fixtures, hand-written edge cases and seeded random text.
"""

import json
import random
from pathlib import Path

import jmespath

from cloud_metadata import functions, registry

ROOT = Path(__file__).parent.parent.parent
FIXTURES = ROOT / "tests/fixtures"
OUT = Path(__file__).parent.parent / "internal/functions/testdata/cases.json"

OPTIONS = functions.get_options()
FUNCTIONS = ("first_ipv6", "ipv6_private", "ipv6_public")
CASES: list[dict] = []


def add(expression: str, data: object) -> None:
    """Record what Python does with ``expression`` on ``data``."""
    case = {"expr": expression, "data": data}
    try:
        value = jmespath.search(expression, data, options=OPTIONS)
        # Text, not a decoded value: a decoder that turns every number into a
        # float would hide a large integer that lost digits.
        case["json"] = json.dumps(value, separators=(",", ":"))
        case["ok"] = True
    except jmespath.exceptions.JMESPathError as err:
        case["ok"] = False
        case["error"] = type(err).__name__
    CASES.append(case)


def provider_expressions() -> None:
    """Every provider key expression on every fixture of that provider."""
    for spec in registry.specs():
        for key, (document, expression) in spec.keys.items():
            if expression is None:
                continue
            for path in sorted((FIXTURES / spec.name).glob(f"{document}*")):
                text = path.read_text()
                data = json.loads(text) if path.suffix == ".json" else text
                add(expression, data)
                CASES[-1]["why"] = f"{spec.name} {key} on {path.name}"


STRINGS = [
    None, "", "a", "/", "//", "a/b", "a/b/", "a/b//", "/a",
    "projects/1/zones/us-central1-a", "us-central1-a", "us-central1", "a-b", "-a", "-",
    "eu-west-1a", "zone-A", "x-ab", "x-1", "\u00e9/\u00fc", "a b/c d",
    "a-b\n", "a-b\n\n", "a\n-b", "-b\n", "us-central1-a\n", "x-b\r\n", "a-B\n", "\n",
]  # fmt: skip


def string_functions() -> None:
    """``basename`` and ``strip_zone_suffix`` on strings and wrong types."""
    for text in STRINGS:
        for name in ("basename", "strip_zone_suffix"):
            add(f"{name}(@)", text)
            add(f"{name}(x)", {"x": text})
    for name in ("basename", "strip_zone_suffix"):
        for bad in (1, 1.5, True, [], {}, ["a"], {"a": 1}):
            add(f"{name}(@)", bad)
    add("strip_zone_suffix(basename(@))", "projects/1/zones/us-central1-a")
    add("strip_zone_suffix(basename(@))", "projects/1/zones/us-central1-a/")
    add("basename(missing)", {})
    add("basename()", {})
    add("basename(@, @)", "a")


ADDRESSES = [
    None, "", "::", "::1", "2001:db8::1", "2001:db8::1/64", "fd20:1::/96", "fd20:1::",
    "fc00::1", "fdff::1", "fe80::1", "fe80::1%eth0", "2408::1", "3fff::1", "1fff::1",
    "4000::1", "1.2.3.4", "::ffff:1.2.3.4", "::ffff:102:304", "[2408::1]",
    '["2408::1","2408::2"]', "['2408::1', '2408::2']", "2408::1,2408::2",
    "2408::1\n2408::2\n", " 2408::1 ", "[2408::1", "2408::1/", "2408::1/abc", "/64",
    "abc", "g::1", "2001:db8:::1", "1:2:3:4:5:6:7:8", "1:2:3:4:5:6:7:8:9",
    "1:2:3:4:5:6:7", "0:0:0:0:0:0:0:1", "00001::1", "0001::1", "FD00::1", "FC00::",
    "2000::", "3fff:ffff:ffff:ffff:ffff:ffff:ffff:ffff", "1::2::3", "::ffff:0:0",
    "64:ff9b::1.2.3.4", "2001:db8::1%", "2001:db8::1%1", "fe80::1%a%b",
    "\u0662::1", "2001:db8::\u0661", "fd00::1 2408::1", "garbage 2408::1 garbage",
    "2408::1;2408::2", "2408::1|2408::2", ["2408::1"], ["fd00::1", "2408::1"],
    ["fd00::1/64", "2408::1/64"], [None], [1, "2408::1"], [["2408::1"]],
    [[["fd00::1"]], "2408::1"], [{"a": "2408::1"}], [True], [], [""],
    ["fe80::1", "2408::1"], ["1.2.3.4"], ['["2408::1"]'], ["2408::1,fd00::1"],
]  # fmt: skip

SEPARATORS = (
    "\u00a0", "\u0085", "\x1c", "\x1d", "\x1e", "\x1f", "\u2003", "\u3000",
    "\u2028", "\u200b", "\ufeff", "\x0b", "\x0c", "\u1680", "\u180e",
)  # fmt: skip


def address_functions() -> None:
    """The three IPv6 helpers on hand-written inputs."""
    for value in ADDRESSES:
        for name in FUNCTIONS:
            add(f"{name}(@)", value)
            add(f"{name}(x)", {"x": value})
    for name in FUNCTIONS:
        for bad in (1, 1.5, True, {}, {"a": "2408::1"}):
            add(f"{name}(@)", bad)
        add(f"{name}()", {})
    add("first_ipv6([a, b])", {"a": None, "b": "2408::1"})
    add("first_ipv6([a, b])", {"a": "fd00::1", "b": "2408::1"})
    add("first_ipv6([a, b])", {"a": None, "b": None})
    add("first_ipv6([a, b])", {})
    for sep in SEPARATORS:
        for name in FUNCTIONS:
            add(f"{name}(@)", f"junk{sep}2408::1{sep}fd00::2")
            add(f"{name}(@)", f"fd00::1{sep}2408::1")


IMAGE_PARTS = ("publisher", "offer", "sku", "version", "exactVersion")
IMAGE_VALUES = ("canonical", "", " ", " Padded\n", "22.04.1", None, 1, True, ["x"], {})


def image_urn_cases() -> None:
    """``image_urn`` on complete, partial and odd image references."""
    full = {
        "publisher": "canonical",
        "offer": "ubuntu",
        "sku": "22_04",
        "version": "latest",
        "exactVersion": "22.04.1",
    }
    add("image_urn(@)", full)
    add("image_urn(@)", {})
    add("image_urn(@)", None)
    add("image_urn(x)", {})
    add("image_urn(x)", {"x": full})
    add("image_urn()", {})
    for bad in ("text", 1, 1.5, True, [], [full]):
        add("image_urn(@)", bad)
    for part in IMAGE_PARTS:
        for value in IMAGE_VALUES:
            add("image_urn(@)", {**full, part: value})
        missing = dict(full)
        del missing[part]
        add("image_urn(@)", missing)
    add("image_urn(@)", {**full, "exactVersion": "", "version": ""})
    add("id || image_urn(ref)", {"id": "/x", "ref": full})
    add("id || image_urn(ref)", {"id": "", "ref": full})
    add("id || image_urn(ref)", {"id": "", "ref": {**full, "sku": ""}})


def fuzz(seed: int, count: int) -> None:
    """Random text, and addresses near the private and public ranges."""
    # A fixed seed makes the corpus reproducible. It is not used for security.
    rng = random.Random(seed)  # noqa: S311
    alphabet = "0123456789abcdefABCDEF:.%/[]\"', \n-xg"

    def junk() -> str:
        return "".join(rng.choice(alphabet) for _ in range(rng.randint(0, 24)))

    def address() -> str:
        groups = [
            format(rng.getrandbits(rng.choice([4, 8, 12, 16])), "x")
            for _ in range(rng.randint(1, 8))
        ]
        text = ":".join(groups)
        roll = rng.random()
        if roll < 0.3:  # noqa: PLR2004
            text = text.replace(":", "::", 1)
        if roll > 0.9:  # noqa: PLR2004
            text = "::" + text
        if rng.random() < 0.2:  # noqa: PLR2004
            text += "/" + str(rng.randint(0, 130))
        return text

    def near_ranges() -> str:
        first = rng.choice(
            ["fc", "fd", "20", "2a", "24", "3f", "40", "1f", "fe", "00", "ff"]
        )
        rest = ":".join(
            format(rng.getrandbits(16), "x") for _ in range(rng.randint(1, 7))
        )
        text = first + format(rng.getrandbits(8), "02x") + ":" + rest
        if rng.random() < 0.3:  # noqa: PLR2004
            text += "%" + rng.choice(["eth0", "1", "", "a%b", "\u00e9"])
        if rng.random() < 0.3:  # noqa: PLR2004
            text += "/" + str(rng.randint(0, 128))
        return text

    for _ in range(count):
        parts = [rng.choice([junk, address])() for _ in range(rng.randint(1, 4))]
        text = rng.choice([" ", ",", "\n", ", ", '","']).join(parts)
        for name in FUNCTIONS:
            add(f"{name}(@)", text)
            add(f"{name}(@)", parts)
        parts = [near_ranges() for _ in range(rng.randint(1, 3))]
        for name in FUNCTIONS:
            add(f"{name}(@)", rng.choice([" ", ",", "\n"]).join(parts))
            add(f"{name}(@)", parts)
    for _ in range(count):
        text = "".join(rng.choice("abc/-z1 ") for _ in range(rng.randint(0, 10)))
        add("basename(@)", text)
        add("strip_zone_suffix(@)", text)


# Expressions that users are likely to give to the query command. The Go version
# uses a different JMESPath library, so these show where the two differ.
DIALECT = {
    "google/instance.json": [
        "id", "name", "networkInterfaces[*].ip", "networkInterfaces[0]",
        "networkInterfaces[].network", "tags", "tags[0]", "tags[-1]", "tags[:1]",
        "tags[::-1]", "length(tags)", "keys(@)", "values(networkInterfaces[0])",
        "sort(tags)", "reverse(tags)", "join(',', tags)", "contains(tags, 'x')",
        "starts_with(zone, 'projects')", "ends_with(zone, 'a')", "to_string(id)",
        "to_number(id)", "type(id)", "type(tags)", "type(@)",
        "max_by(networkInterfaces, &ip)", "sort_by(networkInterfaces, &ip)[0].ip",
        "not_null(foo, id)", 'merge(@, `{"x": 1}`)', "{a: id, b: name}", "[id, name]",
        "networkInterfaces[?ip != `null`].ip", "id || name", "!tags", "length(id)",
        "abs(`-1`)", "ceil(`1.2`)", "floor(`1.8`)", "sum([`1`,`2`])",
        "avg([`1`,`2`])", "min([`3`,`1`])", "to_array(id)",
        "map(&length(@), networkInterfaces)", "`1.5`", "`1`", "length(`[1,2,3]`)",
        '"id"', "'raw'", "@", "*", "*.id", "[*]", "[]", "foo.bar",
        "networkInterfaces[0].ip.x", "tags[10]", "tags[1:]", "id == name",
        "id != name", "length(networkInterfaces) > `1`", "tags | [0]",
        "networkInterfaces[*] | [0].ip", "join('-', [name, id])", "join(',', [id])",
        "to_number('abc')", "to_string(tags)", "length()", "sort(tags, tags)",
        "split(name, '-')", "trim(name)", "lower(name)", "upper(name)",
        "replace(name, '-', '_')",
    ],
    "oracle/vnics.json": [
        "[0].privateIp", "[*].privateIp", "[0].ipv6Addresses[0]", "length(@)", "[0]",
        "[?vlanTag > `0`]", "max_by(@, &vlanTag).vlanTag", "[].macAddr",
    ],
    "amazon/identity.json": [
        "instanceId", "region", "keys(@)", "length(@)", "pendingTime", "to_string(@)",
        "{id: instanceId}", "@.instanceId", "privateIp || instanceId",
    ],
    "microsoft/instance.json": [
        "compute.vmId", "network.interface[0].ipv4.ipAddress[0].privateIpAddress",
        "compute.tagsList", "compute.tagsList[*].name", "length(network.interface)",
        "compute.zone", "compute.osProfile", "to_number(compute.platformFaultDomain)",
        "image_urn(compute.storageProfile.imageReference)",
        "compute.storageProfile.imageReference.id || image_urn(compute.storageProfile.imageReference)",
    ],
}  # fmt: skip


SYNTHETIC = {
    "name": "example-vm",
    "tags": ["web", "db", "cache"],
    "nums": [3, 1, 2, 2.5],
    "nested": {"b": 1, "a": {"z": [1, 2], "y": None}, "c": "text"},
    "items": [{"n": "b", "v": 2}, {"n": "a", "v": 1}, {"n": "c", "v": 3}],
    "empty": [],
    "flag": True,
    "big": 12345678901234567890,
}
SYNTHETIC_EXPRESSIONS = [
    "tags", "tags[0]", "tags[-1]", "tags[1:]", "tags[:2]", "tags[::-1]", "tags[10]",
    "length(tags)", "sort(tags)", "reverse(tags)", "join(',', tags)",
    "contains(tags, 'db')", "contains(name, 'vm')", "starts_with(name, 'ex')",
    "ends_with(name, 'vm')", "tags[?@ == 'db']", "tags[?length(@) > `2`]",
    "nums", "sort(nums)", "max(nums)", "min(nums)", "sum(nums)", "avg(nums)",
    "nums[?@ > `2`]", "length(nums)", "abs(`-3`)", "ceil(nums[3])", "floor(nums[3])",
    "items[*].n", "items[?v > `1`].n", "sort_by(items, &v)[*].n", "max_by(items, &v).n",
    "min_by(items, &v).n", "map(&v, items)", "items[0]", "items[-1].v",
    "keys(nested)", "values(nested)", "nested.*", "nested.a.z", "nested.a.y",
    "nested.*.z", "to_string(nested)", "to_string(tags)", "to_string(name)",
    "to_number('42')", "to_number(name)", "to_array(name)", "to_array(tags)",
    "type(name)", "type(tags)", "type(nested)", "type(nums[0])", "type(flag)",
    "type(missing)", "not_null(missing, name)", "merge(nested, `{\"c\": 1}`)",
    "[name, length(tags)]", "{n: name, t: length(tags)}", "name || tags",
    "missing || name", "!flag", "!empty", "!tags", "empty", "length(empty)",
    "[*]", "*", "@", "tags | length(@)", "items[*] | [0].n", "flag && name",
    "nested.a | keys(@)", "length(nested)", "length(name)", "length(flag)",
    "big", "to_string(big)", "to_number(to_string(big))", "type(big)",
    "name == 'example-vm'", "tags == `[\"web\",\"db\",\"cache\"]`",
    "nums[0] < nums[1]", "zip(tags, nums)", "split(name, '-')", "trim(name)",
    "lower(name)", "upper(name)", "replace(name, '-', '_')", "abs(name)",
    "sort(items)", "join(',', nums)", "tags[0:1]", "items[::2].n", "nums[::-2]",
]  # fmt: skip


def dialect_expressions() -> None:
    """Common expressions, to compare the two JMESPath dialects."""
    for expression in SYNTHETIC_EXPRESSIONS:
        add(expression, SYNTHETIC)
        CASES[-1]["why"] = "dialect synthetic"
    for path, expressions in DIALECT.items():
        provider, name = path.split("/")
        data = json.loads((FIXTURES / provider / name).read_text())
        for expression in expressions:
            add(expression, data)
            CASES[-1]["why"] = f"dialect {path}"


def build() -> str:
    """Return the text of the corpus file."""
    CASES.clear()
    provider_expressions()
    dialect_expressions()
    string_functions()
    address_functions()
    image_urn_cases()
    fuzz(seed=20260101, count=250)
    return json.dumps(CASES, separators=(",", ":"), ensure_ascii=True) + "\n"


def main() -> None:
    """Write the corpus file."""
    OUT.parent.mkdir(parents=True, exist_ok=True)
    OUT.write_text(build())
    failed = sum(not c["ok"] for c in CASES)
    print(
        f"wrote {OUT} ({OUT.stat().st_size} bytes): {len(CASES)} cases, {failed} errors"
    )


if __name__ == "__main__":
    main()
