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
