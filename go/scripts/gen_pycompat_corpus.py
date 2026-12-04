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

"""Write the expected output of the Python helpers that pycompat reproduces.

Run from the repository root:

    python go/scripts/gen_pycompat_corpus.py

The Go tests in ``go/internal/pycompat`` read the result. The output is
deterministic, so a changed file means a changed behaviour.
"""

import json
import math
import random
import struct
from pathlib import Path
from urllib.parse import quote

OUT = Path(__file__).parent.parent / "internal/pycompat/testdata/corpus.json"

STRINGS = [
    "",
    " ",
    "plain",
    "  padded  ",
    "tab\tnew\nline\r",
    "quote'single",
    'quote"double',
    "both'\"",
    "back\\slash",
    "del\x7fchar",
    "nul\x00byte",
    "bell\x07",
    "\x08\x0c",
    "\x1c\x1d\x1e\x1f sep",
    "\x85next line",
    "\xa0nbsp\xa0",
    "\u2003em space\u3000",
    "\u2028line sep\u2029",
    "\u200bzero width",
    "\ufeffbom",
    "caf\xe9",
    "\u65e5\u672c\u8a9e",
    "emoji \U0001f600 and \U0001f4a9",
    "\U0010ffff",
    "\ud7ff\ue000",
    "a/b/c",
    "a b&c=d?e#f",
    "00:1a:2b:3c:4d:5e",
    "../../etc/passwd",
    "100% sure",
    "~tilde_under.dot-dash",
    "{braces}",
]


def _random_floats() -> list[float]:
    # A fixed seed makes the corpus reproducible. It is not used for security.
    rng = random.Random(20260101)  # noqa: S311
    values = [
        0.0,
        -0.0,
        0.5,
        -0.5,
        1.5,
        0.1,
        0.2 + 0.1,
        1 / 3,
        2 / 3,
        1e-4,
        1e-5,
        0.0001234,
        0.00001234,
        123456789.123,
        1e15 + 0.5,
        1e15,
        9999999999999998.0,
        1e16,
        1.5e16,
        1e17,
        1.2345678901234567e17,
        1e22,
        1e100,
        1.7976931348623157e308,
        5e-324,
        2.2250738585072014e-308,
        1e-100,
        12345.678,
        100.25,
        0.000123,
    ]
    for _ in range(400):
        bits = rng.getrandbits(64)
        value = struct.unpack("<d", struct.pack("<Q", bits))[0]
        if math.isfinite(value):
            values.append(value)
    for _ in range(300):
        values.append(round(rng.uniform(-1e6, 1e6), rng.randint(0, 8)))
    for _ in range(100):
        values.append(rng.randint(-(10**17), 10**17) * 1.0)
    return values


DOCUMENTS = [
    "null",
    "true",
    "false",
    "0",
    "-12",
    "3.25",
    '"text"',
    '"quote\\" back\\\\ nl\\n tab\\t \\u00e9 \\ud83d\\ude00 \\u007f"',
    "[]",
    "{}",
    "[[],{}]",
    '{"b": 1, "a": 2}',
    '{"z": {"y": [1, 2, {"x": null}], "a": "A"}, "m": []}',
    '{"dup": 1, "other": 2, "dup": 3}',
    '{"unicode \\u00e9": "\\u65e5\\u672c", "emoji": "\\ud83d\\ude00"}',
    '{"empty": {}, "list": [], "nested": [[1], [2, [3]]]}',
    '{"ints": [0, -1, 9007199254740993, 12345678901234567890], "f": [1.0, 2.5, -0.5]}',
    "[1.0, 2.50, 1e3, 1E-7, 0.1e1, -0.0, 1.0e22, 100000000000000000000.0, -5, -0, 0.0]",
    "[1.5e300, 5e-324, 0.1, 0.30000000000000004, 123456789.123456789, 1e16, 1e15]",
    '{"ocpus": 1.0, "memoryInGBs": 16.0, "id": 12345678901234567890123}',
    '{"neg": -9007199254740993, "e": 12345.6789e-3}',
    '  {"leading": "space"}  ',
    '{"id": "i-0123456789abcdef0", "tags": [{"k": "Name", "v": "web"}]}',
]


def build() -> str:
    """Return the text of the corpus file."""
    corpus = {
        "floats": [
            {
                "bits": struct.unpack("<Q", struct.pack("<d", value))[0],
                "repr": repr(value),
            }
            for value in _random_floats()
        ],
        "strings": [
            {
                "value": text,
                "repr": repr(text),
                "json": json.dumps(text),
                "quote": quote(text, safe=":"),
                "quote_query": quote(text, safe=""),
                "strip": text.strip(),
            }
            for text in STRINGS
        ],
        "documents": [
            {
                "body": body,
                "indent": json.dumps(json.loads(body), indent=2),
                "compact": json.dumps(json.loads(body), separators=(",", ":")),
            }
            for body in DOCUMENTS
        ],
        "templates": [
            {
                "template": template,
                "values": values,
                "result": template.format(**values),
            }
            for template, values in [
                ("/a/{mac}/b", {"mac": "00:11"}),
                ("/{x}/{y}", {"x": "1", "y": "2"}),
                ("/{{literal}}/{x}", {"x": "v"}),
                ("/no/placeholders", {}),
                ("{x}{x}", {"x": "ab"}),
                ("}}{{", {}),
            ]
        ],
    }
    return json.dumps(corpus, indent=1, ensure_ascii=True) + "\n"


def main() -> None:
    """Write the corpus file."""
    OUT.write_text(build())
    print(f"wrote {OUT} ({OUT.stat().st_size} bytes)")


if __name__ == "__main__":
    main()
