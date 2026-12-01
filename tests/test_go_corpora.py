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


"""The corpora that the Go tests read must match what Python produces now.

``go/scripts/gen_*_corpus.py`` run the Python implementation and write the
expected results that the Go tests replay. If Python behaviour or a provider
file changes and the corpus is not regenerated, the Go tests would keep passing
against stale expectations. These tests rebuild each corpus in memory and fail
if the committed file differs.

To fix a failure, run the generator named in the message and review the diff.
"""

import importlib.util
import json
import os
import sys
from pathlib import Path

import pytest

from cloud_metadata import _http

ROOT = Path(__file__).parent.parent
SCRIPTS = ROOT / "go" / "scripts"

pytestmark = pytest.mark.skipif(
    not SCRIPTS.is_dir(),
    reason="the Go sources are not part of this source tree (for example an sdist)",
)

# generator -> corpus file that it writes
CORPORA = {
    "gen_pycompat_corpus": "go/internal/pycompat/testdata/corpus.json",
    "gen_functions_corpus": "go/internal/functions/testdata/cases.json",
    "gen_cli_corpus": "go/internal/cli/testdata/corpus.json",
}


def _load(name):
    """Import a generator script. Each call gives a module with fresh state."""
    spec = importlib.util.spec_from_file_location(name, SCRIPTS / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _first_difference(committed, rebuilt):
    old, new = committed.splitlines(), rebuilt.splitlines()
    for number, (a, b) in enumerate(zip(old, new, strict=False), start=1):
        if a != b:
            return f"line {number}:\n  committed: {a[:200]}\n  rebuilt:   {b[:200]}"
    return f"the committed file has {len(old)} lines and the rebuilt one {len(new)}"


@pytest.mark.parametrize("name", CORPORA)
def test_corpus_is_up_to_date(name, monkeypatch):
    # The CLI generator replaces the HTTP opener and changes the environment.
    monkeypatch.setattr(_http, "_OPENER", _http._OPENER)
    for variable in ("COLUMNS", "DMI_DIR_PATH", "CLOUD_METADATA_PROVIDER", "PATH"):
        monkeypatch.setenv(variable, os.environ.get(variable, ""))
    path = ROOT / CORPORA[name]
    committed = path.read_text(encoding="utf-8")
    if name == "gen_cli_corpus":
        version = json.loads(committed)["python"]
        here = "{}.{}".format(*sys.version_info[:2])
        if version != here:
            pytest.skip(f"the CLI corpus is for Python {version}, this is {here}")
    rebuilt = _load(name).build()
    assert rebuilt == committed, (
        f"{CORPORA[name]} is out of date: run "
        f"`poetry run python go/scripts/{name}.py` and review the diff.\n"
        f"First difference at {_first_difference(committed, rebuilt)}"
    )


def test_every_generator_has_a_corpus():
    scripts = {p.stem for p in SCRIPTS.glob("gen_*_corpus.py")}
    assert scripts == set(CORPORA)
    for relative in CORPORA.values():
        assert (ROOT / relative).is_file()


def test_the_cli_corpus_names_a_python_version():
    corpus = json.loads((ROOT / CORPORA["gen_cli_corpus"]).read_text("utf-8"))
    major, minor = corpus["python"].split(".")
    assert major.isdigit()
    assert minor.isdigit()
