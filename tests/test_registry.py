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

from cloud_metadata import engine, providers
from cloud_metadata.errors import ProviderNotDetected
from cloud_metadata.providers._spec import Document, ProviderSpec


@pytest.fixture(autouse=True)
def _isolated_registry(monkeypatch):
    monkeypatch.setattr(providers, "_registry", {})
    monkeypatch.setattr(providers, "_callbacks", list(providers._callbacks))


def spec(name):
    return ProviderSpec(name=name)


def test_empty_registry():
    assert providers.providers() == ()
    assert providers.specs() == ()


def test_register_keeps_registration_order():
    for name in ("b", "a", "c"):
        providers.register(spec(name))
    assert providers.providers() == ("b", "a", "c")
    assert [s.name for s in providers.specs()] == ["b", "a", "c"]


def test_get_spec():
    a = spec("a")
    providers.register(a)
    assert providers.get_spec("a") is a


def test_get_spec_unknown_lists_registered_names():
    providers.register(spec("a"))
    with pytest.raises(ProviderNotDetected, match=r"'nope'.*registered: a"):
        providers.get_spec("nope")


def test_duplicate_name_raises_value_error():
    providers.register(spec("a"))
    with pytest.raises(ValueError, match=r"name.*'a'.*already registered"):
        providers.register(spec("a"))


def test_replace_keeps_position_and_swaps_spec():
    providers.register(spec("a"))
    providers.register(spec("b"))
    new = ProviderSpec(name="a", dmi_match=("x",))
    providers.register(new, replace=True)
    assert providers.providers() == ("a", "b")
    assert providers.get_spec("a") is new


def test_register_rejects_non_spec():
    with pytest.raises(TypeError, match="ProviderSpec"):
        providers.register({"name": "a"})


def test_unregister():
    providers.register(spec("a"))
    providers.register(spec("b"))
    providers.unregister("a")
    assert providers.providers() == ("b",)


def test_unregister_unknown_raises():
    with pytest.raises(ProviderNotDetected, match="unknown provider 'a'"):
        providers.unregister("a")


def test_reregistering_after_unregister_goes_last():
    providers.register(spec("a"))
    providers.register(spec("b"))
    providers.unregister("a")
    providers.register(spec("a"))
    assert providers.providers() == ("b", "a")


def test_callbacks_run_on_register_replace_and_unregister():
    calls = []
    providers.add_change_callback(lambda: calls.append(1))
    providers.register(spec("a"))
    providers.register(spec("a"), replace=True)
    providers.unregister("a")
    assert len(calls) == 3


def test_callback_is_not_added_twice():
    calls = []

    def callback():
        calls.append(1)

    providers.add_change_callback(callback)
    providers.add_change_callback(callback)
    providers.register(spec("a"))
    assert calls == [1]


def test_failed_register_does_not_notify():
    providers.register(spec("a"))
    calls = []
    providers.add_change_callback(lambda: calls.append(1))
    with pytest.raises(ValueError, match="already registered"):
        providers.register(spec("a"))
    assert calls == []


def test_changes_clear_engine_caches(imds):
    imds.add("GET", "http://h/d", "one")
    first = ProviderSpec(
        name="a",
        base_urls=("http://h",),
        documents={"d": Document("/d", "text")},
    )
    providers.register(first)
    assert engine.fetch_document(first, "d") == "one"
    engine._documents[("a", "d")] = "stale"
    providers.register(first, replace=True)
    assert engine._documents == {}
    engine._documents[("a", "d")] = "stale"
    providers.unregister("a")
    assert engine._documents == {}
