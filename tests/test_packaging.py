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


"""The two RPM specs must agree with each other and with the source tree.

Neither spec can be built on a development machine without rpm-build, so these
tests check what can go wrong without building: a version that differs from
``pyproject.toml``, a conflict that only goes one way, a Go version that the
build host may not have, and sources that the spec and the script name
differently.
"""

import re
import tomllib
from pathlib import Path

import pytest

ROOT = Path(__file__).parent.parent
PYTHON_SPEC = ROOT / "python-cloud-metadata.spec"
GO_SPEC = ROOT / "cloud-metadata.spec"
SOURCES_SCRIPT = ROOT / "go" / "scripts" / "make-rpm-sources.sh"

pytestmark = pytest.mark.skipif(
    not (PYTHON_SPEC.is_file() and GO_SPEC.is_file()),
    reason="the spec files are not part of this source tree (for example an sdist)",
)


def tags(path, name):
    """Return the values of every ``Name:`` line of a spec."""
    pattern = rf"^{re.escape(name)}:\s*(.+?)\s*$"
    return re.findall(pattern, path.read_text(encoding="utf-8"), re.MULTILINE)


def test_both_specs_have_the_version_of_the_project():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))
    version = project["tool"]["poetry"]["version"]
    assert tags(PYTHON_SPEC, "Version") == [version]
    assert tags(GO_SPEC, "Version") == [version]


def test_bumpversion_knows_every_file_that_has_the_version():
    # bump-my-version rewrites these files. A file that has the version but is
    # missing here would be left behind at the old version.
    project = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))
    config = project["tool"]["bumpversion"]
    assert config["current_version"] == project["tool"]["poetry"]["version"]
    files = {entry["filename"] for entry in config["files"]}
    assert files == {
        "pyproject.toml",
        "src/cloud_metadata/__init__.py",
        "python-cloud-metadata.spec",
        "cloud-metadata.spec",
    }


def test_the_metadata_is_readable_by_poetry_core_1_8_1():
    # SLE 15 SP7 builds with poetry-core 1.8.1, which ignores the PEP 621
    # [project] table and has no dependency groups from PEP 735.
    project = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))
    assert "project" not in project
    assert "dependency-groups" not in project
    assert project["tool"]["poetry"]["dependencies"]["python"] == ">=3.11"
    assert project["build-system"]["requires"] == ["poetry-core>=1.8.1"]


def test_the_package_is_marked_as_typed():
    # PEP 561: without py.typed, type checkers ignore the annotations of the
    # installed package. Poetry packages every file under the package directory,
    # and the spec packages the whole directory.
    assert (ROOT / "src" / "cloud_metadata" / "py.typed").is_file()


def test_the_go_package_conflicts_with_every_python_flavour():
    assert tags(GO_SPEC, "Name") == ["cloud-metadata"]
    assert tags(GO_SPEC, "Conflicts") == ["cloud-metadata-python"]
    assert "cloud-metadata-python" in tags(PYTHON_SPEC, "Provides")


def test_every_python_flavour_conflicts_with_the_go_package():
    assert "cloud-metadata" in tags(PYTHON_SPEC, "Conflicts")


def test_neither_package_conflicts_with_itself_or_its_own_flavours():
    # The Python flavours provide cloud-metadata-python. If they also conflicted
    # with it, no two of them could be installed together, and the update
    # alternatives for /usr/bin/cloud-metadata would be pointless.
    assert "cloud-metadata-python" not in tags(PYTHON_SPEC, "Conflicts")
    # The Go package is called cloud-metadata. It must not provide the name that
    # it conflicts with.
    assert "cloud-metadata-python" not in tags(GO_SPEC, "Provides")
    assert "cloud-metadata" not in tags(GO_SPEC, "Conflicts")


def test_the_go_build_requires_the_go_that_go_mod_asks_for():
    go_mod = (ROOT / "go" / "go.mod").read_text("utf-8")
    wanted = re.search(r"^go (\d+\.\d+)", go_mod, re.MULTILINE).group(1)
    requires = tags(GO_SPEC, "BuildRequires")
    assert f"golang(API) >= {wanted}" in requires


def test_the_spec_and_the_script_agree_on_the_source_names():
    script = SOURCES_SCRIPT.read_text("utf-8")
    assert tags(GO_SPEC, "Source0") == ["cloud-metadata-%{version}.tar.gz"]
    assert 'cloud-metadata-$version.tar.gz"' in script
    (vendor,) = tags(GO_SPEC, "Source1")
    assert vendor in script


def test_the_go_spec_ships_the_license_of_every_vendored_module():
    go_mod = (ROOT / "go" / "go.mod").read_text("utf-8")
    modules = re.findall(r"^\s*(?:require\s+)?(\S+\.\S+/\S+) v", go_mod, re.MULTILINE)
    assert modules, "no modules found in go.mod"
    files = GO_SPEC.read_text("utf-8")
    for module in modules:
        assert f"%license go/vendor/{module}/LICENSE" in files, module


def test_the_go_binary_is_not_built_with_cgo():
    # The container image needs a static binary, and so does the guard in
    # go/Containerfile. The RPM may use PIE, but never needs a C compiler.
    text = GO_SPEC.read_text("utf-8")
    assert "CGO_ENABLED=0" in text
    assert "gcc" not in "".join(tags(GO_SPEC, "BuildRequires"))


def test_every_spec_has_a_changes_file_with_an_entry():
    for spec in (PYTHON_SPEC, GO_SPEC):
        changes = spec.with_suffix(".changes")
        assert changes.is_file(), changes.name
        assert changes.read_text("utf-8").startswith("-" * 67 + "\n")


# --- the gcemetadata command ---------------------------------------------------------


def test_the_gcemetadata_script_points_at_the_command():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))
    scripts = project["tool"]["poetry"]["scripts"]
    assert scripts["gcemetadata"] == "cloud_metadata.compat.gcemetadata:main"
    assert scripts["cloud-metadata"] == "cloud_metadata.cli:main"
    from cloud_metadata.compat import gcemetadata  # noqa: PLC0415

    assert callable(gcemetadata.main)


def test_the_sdist_has_the_man_page_that_the_spec_installs():
    project = tomllib.loads((ROOT / "pyproject.toml").read_text("utf-8"))
    sdist = {
        entry["path"]
        for entry in project["tool"]["poetry"]["include"]
        if entry.get("format") == "sdist"
    }
    assert {"man", "tests"} <= sdist
    assert (ROOT / "man" / "gcemetadata.1").is_file()
    assert "man/gcemetadata.1" in PYTHON_SPEC.read_text("utf-8")


def test_the_python_package_replaces_the_old_gcemetadata_package():
    # %python_subpackages turns "python-" names into the name of a flavour, but
    # the old package is called python-gcemetadata and has no flavours, so the
    # name is written so that the macro does not see it.
    assert tags(PYTHON_SPEC, "Obsoletes") == ["python%{nil}-gcemetadata"]
    assert "gcemetadata" in tags(PYTHON_SPEC, "Provides")
    text = PYTHON_SPEC.read_text("utf-8")
    assert not re.search(
        r"^(Obsoletes|Conflicts|Provides):.*\bpython-gcemetadata", text, re.M
    )


def test_the_gcemetadata_command_is_an_alternative_like_cloud_metadata():
    text = PYTHON_SPEC.read_text("utf-8")
    assert "%python_clone -a %{buildroot}%{_bindir}/gcemetadata" in text
    assert "%python_alternative %{_bindir}/gcemetadata" in text
    assert "%python_install_alternative cloud-metadata gcemetadata" in text
    assert "%python_uninstall_alternative cloud-metadata gcemetadata" in text
    assert "%{_mandir}/man1/gcemetadata.1%{?ext_man}" in text


def test_the_go_package_does_not_claim_gcemetadata():
    # The Go tool has no gcemetadata command, and it conflicts with the Python
    # package, so it must not provide it or replace the old package.
    assert "gcemetadata" not in GO_SPEC.read_text("utf-8").split("%description")[0]


def test_the_man_page_documents_every_option_that_the_help_lists():
    from cloud_metadata.compat import gcemetadata  # noqa: PLC0415

    page = (ROOT / "man" / "gcemetadata.1").read_text("utf-8")
    for flags, _ in gcemetadata.STATIC_HELP:
        for flag in re.findall(r"--?[a-z][a-z-]*", flags):
            assert flag in page, flag
