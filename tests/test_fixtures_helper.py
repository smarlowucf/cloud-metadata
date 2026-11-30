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

import pytest

from cloud_metadata import engine
from cloud_metadata.providers._spec import Document, ProviderSpec


def test_add_fixture_serves_a_file(imds, tmp_path):
    (tmp_path / "demo").mkdir()
    (tmp_path / "demo" / "doc.json").write_text('{"a": 1}')
    imds.fixtures_root = tmp_path
    imds.add_fixture("GET", "http://h/doc", "demo", "doc.json")
    spec = ProviderSpec(
        name="demo",
        base_urls=("http://h",),
        documents={"doc": Document("/doc", "json")},
    )
    assert engine.fetch_document(spec, "doc") == {"a": 1}


def test_add_fixture_missing_file_fails_loudly(imds, tmp_path):
    imds.fixtures_root = tmp_path
    with pytest.raises(FileNotFoundError):
        imds.add_fixture("GET", "http://h/doc", "demo", "nope.json")


def test_unrouted_urls_are_unreachable(imds):
    spec = ProviderSpec(
        name="demo",
        base_urls=("http://h",),
        documents={"doc": Document("/doc", "json")},
    )
    with pytest.raises(engine.MetadataUnavailable):
        engine.fetch_document(spec, "doc")
