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

import os
import subprocess
import sys
from pathlib import Path

import jmespath
import pytest

from cloud_metadata import functions


@pytest.mark.parametrize(
    ("path", "expected"),
    [
        ("projects/123/machineTypes/e2-medium", "e2-medium"),
        ("projects/123/zones/us-central1-a", "us-central1-a"),
        ("/leading/slash", "slash"),
        ("trailing/slash/", "slash"),
        ("no-slash", "no-slash"),
        ("", ""),
        ("/", ""),
        (None, None),
    ],
)
def test_basename(path, expected):
    assert functions.basename(path) == expected


@pytest.mark.parametrize(
    ("zone", "expected"),
    [
        ("us-central1-a", "us-central1"),
        ("europe-west4-c", "europe-west4"),
        ("us-central1", "us-central1"),
        ("eu-central-1", "eu-central-1"),
        ("", ""),
        (None, None),
    ],
)
def test_strip_zone_suffix(zone, expected):
    assert functions.strip_zone_suffix(zone) == expected


def search(expression, data):
    return jmespath.search(expression, data, options=functions.get_options())


def test_functions_work_in_expressions():
    data = {"zone": "projects/1/zones/us-central1-a", "machineType": "x/y/e2-small"}
    assert search("basename(machineType)", data) == "e2-small"
    assert search("basename(zone)", data) == "us-central1-a"
    assert search("strip_zone_suffix(basename(zone))", data) == "us-central1"


def test_functions_pass_null_through():
    assert search("basename(missing)", {}) is None
    assert search("strip_zone_suffix(basename(missing))", {}) is None


def test_non_string_argument_is_a_jmespath_error():
    with pytest.raises(jmespath.exceptions.JMESPathError):
        search("basename(n)", {"n": 5})


def test_builtin_functions_still_work():
    assert search("length(items)", {"items": [1, 2, 3]}) == 3


def test_options_are_built_once():
    assert functions.get_options() is functions.get_options()


def test_importing_functions_does_not_load_jmespath():
    src = Path(functions.__file__).resolve().parents[1]
    env = {"PYTHONPATH": str(src), "PATH": os.environ.get("PATH", "")}
    code = (
        "import sys\n"
        "import cloud_metadata.functions\n"
        "assert 'jmespath' not in sys.modules\n"
    )
    result = subprocess.run(  # noqa: S603
        [sys.executable, "-c", code],
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stderr


@pytest.mark.parametrize(
    ("value", "private", "public"),
    [
        (["fd20:1a2b:3c4d::/96"], "fd20:1a2b:3c4d::", None),
        (["2600:1900:4000:1a2b::/96"], None, "2600:1900:4000:1a2b::"),
        (
            ["fd20:1::/96", "2600:1900:4000::/96"],
            "fd20:1::",
            "2600:1900:4000::",
        ),
        (["2600:1900:4000::/96", "fd20:1::/96"], "fd20:1::", "2600:1900:4000::"),
        ("fd20:1::5", "fd20:1::5", None),
        ("2600:1900::5", None, "2600:1900::5"),
        (["fe80::1"], None, None),
        (["::1"], None, None),
        (["10.0.0.1", "not-an-address", 5, None, ""], None, None),
        ([], None, None),
        ("", None, None),
        (None, None, None),
    ],
)
def test_ipv6_classification(value, private, public):
    assert functions.ipv6_private(value) == private
    assert functions.ipv6_public(value) == public


def test_ipv6_helpers_work_in_expressions():
    data = {"nic": {"ipv6s": ["fd20:1::/96", "2600:1900::/96"]}}
    assert search("ipv6_private(nic.ipv6s)", data) == "fd20:1::"
    assert search("ipv6_public(nic.ipv6s)", data) == "2600:1900::"
    assert search("ipv6_public(missing)", data) is None
    assert search("ipv6_public(nic.ipv6s[0])", data) is None


def test_ipv6_helper_rejects_non_list_non_string():
    with pytest.raises(jmespath.exceptions.JMESPathError):
        search("ipv6_private(n)", {"n": 5})


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("[2408:4000:325:a204::e4e]", "2408:4000:325:a204::e4e"),
        ('["2408::1"]', "2408::1"),
        ('["2408::1", "fd20::2"]', "2408::1"),
        ("2408::1, 2408::2", "2408::1"),
        ("2408:db8::/64", "2408:db8::"),
        ("  2408::1\n", "2408::1"),
        (["fd20::1/96", "2408::1"], "fd20::1"),
        (["10.0.0.1", "junk", 5, None, "2408::9"], "2408::9"),
        ("10.0.0.1", None),
        ("[]", None),
        ([], None),
        ("", None),
        (None, None),
    ],
)
def test_first_ipv6(value, expected):
    assert functions.first_ipv6(value) == expected


def test_first_ipv6_works_on_a_string_in_expressions():
    assert search("first_ipv6(@)", "[2408::1]") == "2408::1"
    assert search("first_ipv6(@)", "") is None
    assert search("first_ipv6(items)", {"items": ["x", "2408::7"]}) == "2408::7"


def test_ipv6_private_and_public_read_bracketed_text():
    assert functions.ipv6_private('["fd20::1/96"]') == "fd20::1"
    assert functions.ipv6_public("[2600:1900::5]") == "2600:1900::5"


REFERENCE = {
    "publisher": "canonical",
    "offer": "ubuntu",
    "sku": "22_04",
    "version": "latest",
    "exactVersion": "22.04.1",
}


def test_image_urn_uses_the_exact_version():
    assert functions.image_urn(REFERENCE) == "canonical:ubuntu:22_04:22.04.1"


@pytest.mark.parametrize("exact", ["", None, " ", 1, "missing"])
def test_image_urn_falls_back_to_the_version(exact):
    reference = {**REFERENCE, "exactVersion": exact}
    if exact == "missing":
        del reference["exactVersion"]
    assert functions.image_urn(reference) == "canonical:ubuntu:22_04:latest"


@pytest.mark.parametrize("field", ["publisher", "offer", "sku"])
@pytest.mark.parametrize("bad", ["", "  ", None, 1, ["x"], "missing"])
def test_image_urn_needs_every_part(field, bad):
    reference = {**REFERENCE, field: bad}
    if bad == "missing":
        del reference[field]
    assert functions.image_urn(reference) is None


def test_image_urn_needs_some_version():
    reference = {**REFERENCE, "exactVersion": "", "version": ""}
    assert functions.image_urn(reference) is None


def test_image_urn_of_nothing_or_an_empty_object_is_none():
    assert functions.image_urn(None) is None
    assert functions.image_urn({}) is None


def test_image_urn_strips_white_space_and_keeps_case():
    reference = {**REFERENCE, "publisher": " Canonical\n", "sku": "22_04-LTS"}
    assert functions.image_urn(reference) == "Canonical:ubuntu:22_04-LTS:22.04.1"


def test_image_urn_in_expressions():
    assert (
        search("image_urn(ref)", {"ref": REFERENCE}) == "canonical:ubuntu:22_04:22.04.1"
    )
    assert search("image_urn(ref)", {}) is None
    assert search("id || image_urn(ref)", {"id": "/x/y", "ref": REFERENCE}) == "/x/y"
    assert search("id || image_urn(ref)", {"id": "", "ref": REFERENCE}) is not None


def test_image_urn_rejects_other_types_in_expressions():
    with pytest.raises(jmespath.exceptions.JMESPathError):
        search("image_urn(@)", "text")
