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


import copy
import json
from importlib import resources
from pathlib import Path

import pytest

from cloud_metadata import registry
from cloud_metadata.providers import _loader
from cloud_metadata.providers._spec import STANDARD_KEYS

DATA = Path(str(resources.files("cloud_metadata.providers") / "data"))

MINIMAL = {
    "name": "fake",
    "dmi_match": ["fake"],
    "probes": [{"path": "/"}],
    "base_urls": ["http://169.254.169.254"],
    "request_headers": {"X-Test": "1"},
    "auth": {
        "method": "PUT",
        "path": "/token",
        "apply_header": "X-Token",
        "request_headers": {"X-Ttl": "60"},
    },
    "documents": [
        {"name": "mac", "path": "/mac", "format": "text"},
        {
            "name": "nic",
            "path": "/nic/{mac}",
            "format": "json",
            "params": {"mac": "mac"},
        },
    ],
    "keys": {
        "instance-id": {"document": "nic", "expression": "id"},
        "hostname": {"document": "mac"},
    },
}


def _load(data):
    return _loader.spec_from_dict(data, "fake.json")


def _with(**changes):
    data = copy.deepcopy(MINIMAL)
    data.update(changes)
    return data


def _without(*names):
    return {k: v for k, v in copy.deepcopy(MINIMAL).items() if k not in names}


class TestBuiltinData:
    def test_index_matches_registry_order(self):
        index = json.loads((DATA / "index.json").read_text(encoding="utf-8"))
        assert registry.names()[: len(index["providers"])] == tuple(index["providers"])
        assert [s.name for s in _loader.load_builtins()] == index["providers"]

    def test_every_data_file_is_listed(self):
        index = json.loads((DATA / "index.json").read_text(encoding="utf-8"))
        files = {p.stem for p in DATA.glob("*.json")} - {"index"}
        assert files == set(index["providers"])

    def test_builtin_keys_are_standard_keys(self):
        # Other implementations sort keys by STANDARD_KEYS and do not keep the
        # order of the JSON object, so a built-in must not define extra keys.
        # The one exception is the architecture of AWS: with a single extra
        # key, the Python order (JSON order) and the Go order (sorted by name)
        # are the same. Do not add a second one without changing that.
        extras = {"amazon": {"architecture"}}
        for spec in _loader.load_builtins():
            allowed = set(STANDARD_KEYS) | extras.get(spec.name, set())
            assert set(spec.keys) <= allowed, spec.name

    def test_files_are_stable_json(self):
        # One canonical layout keeps diffs small and the Go copy comparable.
        for path in DATA.glob("*.json"):
            text = path.read_text(encoding="utf-8")
            assert (
                text
                == json.dumps(json.loads(text), indent=2, ensure_ascii=False) + "\n"
            )

    def test_every_provider_has_notes(self):
        for path in DATA.glob("[a-z]*.json"):
            if path.stem == "index":
                continue
            notes = json.loads(path.read_text(encoding="utf-8"))["notes"]
            assert notes
            assert all(isinstance(n, str) and n for n in notes)


class TestSpecFromDict:
    def test_full_example(self):
        spec = _load(MINIMAL)
        assert spec.name == "fake"
        assert spec.dmi_match == ("fake",)
        assert [p.path for p in spec.probes] == ["/"]
        assert spec.request_headers == {"X-Test": "1"}
        assert spec.auth.method == "PUT"
        assert spec.auth.request_headers == {"X-Ttl": "60"}
        assert list(spec.documents) == ["mac", "nic"]
        assert spec.documents["nic"].params == {"mac": "mac"}
        assert spec.keys == {
            "instance-id": ("nic", "id"),
            "hostname": ("mac", None),
        }

    def test_only_name_is_required(self):
        spec = _load({"name": "bare"})
        assert spec.name == "bare"
        assert spec.documents == {}
        assert spec.auth is None

    def test_document_order_is_kept(self):
        data = _with(
            documents=[
                {"name": "z", "path": "/z", "format": "text"},
                {"name": "a", "path": "/a", "format": "text"},
            ],
            keys={},
        )
        assert list(_load(data).documents) == ["z", "a"]

    def test_notes_are_ignored(self):
        assert _load(_with(notes=["one", "two"])) == _load(MINIMAL)

    def test_auth_headers_are_optional(self):
        data = _with(auth={"method": "GET", "path": "/t", "apply_header": "X"})
        assert _load(data).auth.request_headers == {}

    def test_null_expression_means_whole_document(self):
        data = _with(keys={"hostname": {"document": "mac", "expression": None}})
        assert _load(data).keys["hostname"] == ("mac", None)

    @pytest.mark.parametrize(
        ("data", "message"),
        [
            ([], "fake.json: must be an object, got list"),
            ({}, "fake.json: missing field 'name'"),
            (_without("name"), "missing field 'name'"),
            (_with(nmae="x"), "fake.json: unknown field 'nmae'"),
            (_with(name=3), "fake.json: name: must be a string, got int"),
            (_with(notes="text"), "notes: must be a list, got str"),
            (_with(notes=[1]), "notes[0]: must be a string, got int"),
            (_with(dmi_match="amazon"), "dmi_match: must be a list, got str"),
            (_with(dmi_match=[1]), "dmi_match[0]: must be a string, got int"),
            (_with(probes=["/"]), "probes[0]: must be an object, got str"),
            (_with(probes=[{}]), "probes[0]: missing field 'path'"),
            (_with(probes=[{"path": 1}]), "probes[0].path: must be a string"),
            (_with(probes=[{"path": "/", "x": 1}]), "probes[0]: unknown field 'x'"),
            (_with(base_urls={}), "base_urls: must be a list, got dict"),
            (_with(request_headers=[]), "request_headers: must be an object"),
            (_with(request_headers={"a": 1}), "request_headers['a']: must be a string"),
            (_with(auth=[]), "auth: must be an object, got list"),
            (_with(auth={"method": "PUT", "path": "/"}), "auth: missing field"),
            (
                _with(auth={"method": 1, "path": "/", "apply_header": "X"}),
                "auth.method: must be a string",
            ),
            (_with(documents={}), "documents: must be a list, got dict"),
            (_with(documents=[{"name": "a"}]), "documents[0]: missing field 'path'"),
            (
                _with(documents=[{"name": "a", "path": "/", "format": 1}], keys={}),
                "documents[0].format: must be a string",
            ),
            (
                _with(
                    documents=[
                        {"name": "a", "path": "/", "format": "text", "extra": 1}
                    ],
                    keys={},
                ),
                "documents[0]: unknown field 'extra'",
            ),
            (_with(keys=[]), "keys: must be an object, got list"),
            (_with(keys={"a": "mac"}), "keys['a']: must be an object, got str"),
            (_with(keys={"a": {}}), "keys['a']: missing field 'document'"),
            (
                _with(keys={"a": {"document": "mac", "expression": 1}}),
                "keys['a'].expression: must be a string",
            ),
        ],
    )
    def test_structure_errors_name_the_field(self, data, message):
        with pytest.raises(ValueError, match=r"fake\.json") as excinfo:
            _load(data)
        assert message in str(excinfo.value)

    def test_duplicate_document_is_an_error(self):
        data = _with(
            documents=[
                {"name": "a", "path": "/a", "format": "text"},
                {"name": "a", "path": "/b", "format": "text"},
            ],
            keys={},
        )
        with pytest.raises(ValueError, match=r"documents\[1\].name: duplicate"):
            _load(data)

    @pytest.mark.parametrize(
        ("data", "message"),
        [
            (_with(base_urls=["https://x"]), "base_urls[0]: must be an http URL"),
            (_with(keys={"a": {"document": "nope"}}), "unknown document 'nope'"),
            (
                _with(
                    documents=[{"name": "a", "path": "x", "format": "text"}], keys={}
                ),
                "must start with '/'",
            ),
        ],
    )
    def test_spec_validation_errors_name_the_file(self, data, message):
        with pytest.raises(ValueError, match=r"fake\.json") as excinfo:
            _load(data)
        assert message in str(excinfo.value)


class TestLoadBuiltins:
    @staticmethod
    def _fake_data(monkeypatch, tmp_path, files):
        for name, content in files.items():
            (tmp_path / name).write_text(
                content if isinstance(content, str) else json.dumps(content),
                encoding="utf-8",
            )
        monkeypatch.setattr(
            _loader.resources, "files", lambda _package: _Parent(tmp_path)
        )

    def test_loads_in_index_order(self, monkeypatch, tmp_path):
        self._fake_data(
            monkeypatch,
            tmp_path,
            {
                "index.json": {"providers": ["b", "a"]},
                "a.json": {"name": "a"},
                "b.json": {"name": "b"},
            },
        )
        assert [s.name for s in _loader.load_builtins()] == ["b", "a"]

    def test_missing_provider_file(self, monkeypatch, tmp_path):
        self._fake_data(monkeypatch, tmp_path, {"index.json": {"providers": ["a"]}})
        with pytest.raises(ValueError, match=r"a.json: file not found"):
            _loader.load_builtins()

    def test_missing_index(self, monkeypatch, tmp_path):
        self._fake_data(monkeypatch, tmp_path, {})
        with pytest.raises(ValueError, match=r"index.json: file not found"):
            _loader.load_builtins()

    def test_invalid_json(self, monkeypatch, tmp_path):
        self._fake_data(
            monkeypatch,
            tmp_path,
            {"index.json": {"providers": ["a"]}, "a.json": "{not json"},
        )
        with pytest.raises(ValueError, match=r"a.json: invalid JSON"):
            _loader.load_builtins()

    def test_name_must_match_file(self, monkeypatch, tmp_path):
        self._fake_data(
            monkeypatch,
            tmp_path,
            {"index.json": {"providers": ["a"]}, "a.json": {"name": "b"}},
        )
        with pytest.raises(ValueError, match="name 'b' does not match"):
            _loader.load_builtins()

    def test_index_shape(self, monkeypatch, tmp_path):
        self._fake_data(monkeypatch, tmp_path, {"index.json": {"provider": []}})
        with pytest.raises(ValueError, match=r"index\.json: missing field 'providers'"):
            _loader.load_builtins()


class _Parent:
    """Stands in for the package directory: ``/ "data"`` is the fake data dir."""

    def __init__(self, data_dir):
        self._data_dir = data_dir

    def __truediv__(self, name):
        assert name == "data"
        return self._data_dir
