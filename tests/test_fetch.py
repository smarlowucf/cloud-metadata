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

"""Fetching one path: the engine, the API and the CLI."""

import pytest

import cloud_metadata as cm
from cloud_metadata import cli, engine
from cloud_metadata.errors import InvalidPath, KeyNotAvailable, MetadataUnavailable
from cloud_metadata.providers._spec import Auth, ProviderSpec

BASE = "http://fake.test"
DISKS = "/computeMetadata/v1/instance/disks/"
GOOGLE = "http://metadata.google.internal"


def make_spec(**kwargs):
    return ProviderSpec(
        name="fakecloud",
        base_urls=(BASE,),
        request_headers={"X-Flavor": "fake"},
        **kwargs,
    )


def test_fetch_returns_the_stripped_body_and_sends_headers(imds):
    imds.add("GET", f"{BASE}/a/b", "0/\n1/\n\n")
    assert engine.fetch(make_spec(), "/a/b") == "0/\n1/"
    assert imds.headers_of(0) == {"x-flavor": "fake"}


def test_fetch_keeps_the_query_string(imds):
    imds.add("GET", f"{BASE}/a?recursive=true&alt=text", "x")
    assert engine.fetch(make_spec(), "/a?recursive=true&alt=text") == "x"


def test_fetch_is_never_cached(imds):
    imds.add("GET", f"{BASE}/a", "one")
    imds.add("GET", f"{BASE}/a", "two")
    assert engine.fetch(make_spec(), "/a") == "one"
    assert engine.fetch(make_spec(), "/a") == "two"
    assert imds.count("GET", f"{BASE}/a") == 2


def test_an_empty_answer_is_returned(imds):
    imds.add("GET", f"{BASE}/a", "\n")
    assert engine.fetch(make_spec(), "/a") == ""


def test_fetch_uses_the_token_flow(imds):
    spec = make_spec(auth=Auth("PUT", "/token", "X-Token"))
    imds.add("PUT", f"{BASE}/token", "tok")
    imds.add("GET", f"{BASE}/a", "ok")
    assert engine.fetch(spec, "/a") == "ok"
    assert imds.headers_of(1)["x-token"] == "tok"


@pytest.mark.parametrize(
    "path",
    ["", "a", "http://x/a", "/a b", "/a\n", "/a\tb", "/\u00e9", "/a\x7f", "/\x00"],
)
def test_invalid_paths_fail_before_any_request(imds, path):
    with pytest.raises(InvalidPath, match="must start with '/'"):
        engine.fetch(make_spec(), path)
    assert imds.calls == []


def test_invalid_path_is_a_value_error(imds):
    with pytest.raises(ValueError, match="printable ASCII"):
        engine.fetch(make_spec(), "x")


def test_http_404_is_not_available(imds):
    imds.add("GET", f"{BASE}/a", status=404)
    with pytest.raises(
        KeyNotAvailable, match=r"fakecloud: nothing at '/a' \(HTTP 404\)"
    ):
        engine.fetch(make_spec(), "/a")


@pytest.mark.parametrize("status", [400, 403, 500])
def test_other_http_errors_stay_unavailable(imds, status):
    imds.add("GET", f"{BASE}/a", status=status)
    with pytest.raises(MetadataUnavailable) as info:
        engine.fetch(make_spec(), "/a")
    assert info.value.status == status


def test_unreachable_service_is_unavailable(imds):
    with pytest.raises(MetadataUnavailable, match="no metadata service reachable"):
        engine.fetch(make_spec(), "/a")


def test_api_fetch_uses_the_named_provider(imds):
    imds.add("GET", GOOGLE + DISKS, "0/\n")
    assert cm.fetch(DISKS, provider="google") == "0/"
    assert imds.headers_of(0) == {"metadata-flavor": "Google"}


def test_api_fetch_falls_back_to_the_native_ipv6_address(imds):
    imds.add("GET", "http://[fd20:ce::254]" + DISKS, "0/")
    assert cm.fetch(DISKS, provider="google") == "0/"


def test_api_fetch_rejects_a_bad_path_for_an_unknown_provider_first(imds):
    with pytest.raises(cm.ProviderNotDetected):
        cm.fetch("x", provider="nope")


# --- CLI ----------------------------------------------------------------------


def run(capsys, *argv):
    code = cli.main(list(argv))
    out, err = capsys.readouterr()
    return code, out, err


def test_cli_prints_the_answer_alone(imds, capsys):
    imds.add("GET", GOOGLE + DISKS, "0/\n1/\n")
    code, out, err = run(capsys, "fetch", DISKS, "--provider", "google")
    assert (code, out, err) == (0, "0/\n1/\n", "")


def test_cli_prints_an_empty_answer_as_an_empty_line(imds, capsys):
    imds.add("GET", GOOGLE + DISKS, "")
    code, out, _ = run(capsys, "fetch", DISKS, "--provider", "google")
    assert (code, out) == (0, "\n")


def test_cli_requires_a_path(capsys):
    with pytest.raises(SystemExit) as info:
        cli.main(["fetch", "--provider", "google"])
    assert info.value.code == 2
    assert "path" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("argv", "code", "message"),
    [
        (["x", "--provider", "google"], 2, "must start with '/'"),
        (["/a", "--provider", "nope"], 2, "unknown provider"),
        (["/a", "--provider", "google"], 4, "no metadata service"),
    ],
)
def test_cli_exit_codes(imds, capsys, argv, code, message):
    actual, out, err = run(capsys, "fetch", *argv)
    assert actual == code
    assert out == ""
    assert err.startswith("cloud-metadata: error: ")
    assert message in err


def test_cli_missing_path_is_exit_3(imds, capsys):
    imds.add("GET", GOOGLE + DISKS, status=404)
    code, out, err = run(capsys, "fetch", DISKS, "--provider", "google")
    assert (code, out) == (3, "")
    assert "nothing at" in err
