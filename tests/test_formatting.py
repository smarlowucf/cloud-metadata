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

"""Rendering names and values, and the --format option."""

import json

import pytest

import cloud_metadata as cm
from cloud_metadata import cli, formatting

PAIRS = [("zone", "us-central1-a"), ("name", "vm-1")]
TRICKY = [("a-b.c_d", 'x & y <z> "q" \u00e9\n2')]


def test_text_is_the_bare_values():
    assert formatting.render(PAIRS, "text") == "us-central1-a\nvm-1"


def test_text_with_prefix():
    assert (
        formatting.render(PAIRS, "text", prefix=True)
        == "zone: us-central1-a\nname: vm-1"
    )


def test_json_is_an_indented_object():
    out = formatting.render(PAIRS, "json")
    assert out == '{\n  "zone": "us-central1-a",\n  "name": "vm-1"\n}'
    assert json.loads(out) == dict(PAIRS)


def test_json_escapes_like_json_dumps():
    out = formatting.render(TRICKY, "json")
    assert json.loads(out) == dict(TRICKY)
    assert "\\u00e9" in out


def test_json_writes_a_repeated_name_twice():
    out = formatting.render([("a", "1"), ("a", "2")], "json")
    assert out == '{\n  "a": "1",\n  "a": "2"\n}'


def test_xml_is_one_element_per_line_with_escaping():
    assert formatting.render(PAIRS, "xml") == (
        "<zone>us-central1-a</zone>\n<name>vm-1</name>"
    )
    assert formatting.render(TRICKY, "xml") == (
        '<a-b.c_d>x &amp; y &lt;z&gt; "q" \u00e9\n2</a-b.c_d>'
    )


@pytest.mark.parametrize("name", ["", "0", "a b", "a:b", "a<b", "-a", "\u00e9"])
def test_xml_rejects_names_that_are_not_element_names(name):
    with pytest.raises(ValueError, match="cannot be the name of an XML element"):
        formatting.render([(name, "v")], "xml")
    with pytest.raises(ValueError, match="cannot be the name"):
        formatting.render_list(["v"], "xml", name=name)


def test_text_and_json_accept_any_name():
    assert formatting.render([("0", "v")], "text", prefix=True) == "0: v"
    assert json.loads(formatting.render([("a b", "v")], "json")) == {"a b": "v"}


@pytest.mark.parametrize(("fmt", "empty"), [("text", ""), ("json", "{}"), ("xml", "")])
def test_no_pairs(fmt, empty):
    assert formatting.render([], fmt) == empty


def test_render_list():
    assert formatting.render_list(["a", "b"], "text") == "a\nb"
    assert formatting.render_list(["a", "b"], "json") == '[\n  "a",\n  "b"\n]'
    assert formatting.render_list(["a<", "b"], "xml", name="key") == (
        "<key>a&lt;</key>\n<key>b</key>"
    )


@pytest.mark.parametrize(("fmt", "empty"), [("text", ""), ("json", "[]"), ("xml", "")])
def test_empty_list(fmt, empty):
    assert formatting.render_list([], fmt) == empty


def test_unknown_format():
    with pytest.raises(
        ValueError, match="format must be one of text, json, xml, got 'yaml'"
    ):
        formatting.render(PAIRS, "yaml")
    with pytest.raises(ValueError, match="format must be one of"):
        formatting.render_list(["a"], "yaml")


# --- CLI ----------------------------------------------------------------------

BASE = "http://metadata.google.internal"
DISKS = "/computeMetadata/v1/instance/disks/"


def run(capsys, *argv):
    code = cli.main(list(argv))
    out, err = capsys.readouterr()
    return code, out, err


@pytest.fixture
def google(imds):
    imds.add(
        "GET",
        f"{BASE}/computeMetadata/v1/instance/?recursive=true",
        '{"zone": "projects/1/zones/us-central1-a", "id": 7, "tags": ["a", "b"]}',
    )
    imds.add("GET", BASE + DISKS, "0/\n1/&\n")
    return imds


@pytest.mark.parametrize(
    ("fmt", "expected"),
    [
        ("text", "us-central1-a\n"),
        ("json", '{\n  "zone": "us-central1-a"\n}\n'),
        ("xml", "<zone>us-central1-a</zone>\n"),
    ],
)
def test_cli_get_formats(google, capsys, fmt, expected):
    code, out, err = run(capsys, "get", "zone", "--provider", "google", "--format", fmt)
    assert (code, out, err) == (0, expected, "")


@pytest.mark.parametrize(
    ("fmt", "expected"),
    [
        ("text", "0/\n1/&\n"),
        ("json", '{\n  "value": "0/\\n1/&"\n}\n'),
        ("xml", "<value>0/\n1/&amp;</value>\n"),
    ],
)
def test_cli_fetch_formats(google, capsys, fmt, expected):
    code, out, _ = run(capsys, "fetch", DISKS, "--provider", "google", "--format", fmt)
    assert (code, out) == (0, expected)


def test_cli_keys_formats(capsys):
    keys = cm.keys(provider="google")
    assert run(capsys, "keys", "--provider", "google")[1] == "\n".join(keys) + "\n"
    out = run(capsys, "keys", "--provider", "google", "--format", "json")[1]
    assert json.loads(out) == list(keys)
    out = run(capsys, "keys", "--provider", "google", "--format", "xml")[1]
    assert out.splitlines()[0] == "<key>instance-id</key>"


def test_cli_keys_text_prints_nothing_for_no_keys(capsys, monkeypatch):
    monkeypatch.setattr(cm, "keys", lambda **_: ())
    assert run(capsys, "keys", "--provider", "google")[1] == ""
    assert run(capsys, "keys", "--provider", "google", "--format", "json")[1] == "[]\n"


def test_cli_identity_formats(imds, capsys):
    url = "http://169.254.169.254/latest/dynamic/instance-identity/pkcs7"
    imds.add("PUT", "http://169.254.169.254/latest/api/token", "tok")
    imds.add("GET", url, "MII+/=")
    args = ("identity", "pkcs7", "--provider", "amazon", "--format")
    assert run(capsys, *args, "json")[1] == '{\n  "pkcs7": "MII+/="\n}\n'
    assert run(capsys, *args, "xml")[1] == "<pkcs7>MII+/=</pkcs7>\n"


def test_cli_versions_formats(imds, capsys):
    imds.add("GET", f"{BASE}/computeMetadata", "v1/\nbeta/\n")
    args = ("versions", "--provider", "google", "--format")
    assert run(capsys, *args, "json")[1] == '[\n  "v1",\n  "beta"\n]\n'
    assert (
        run(capsys, *args, "xml")[1]
        == "<version>v1</version>\n<version>beta</version>\n"
    )


def test_cli_query_and_raw_formats(google, capsys):
    base = ("--provider", "google")
    assert run(capsys, "query", "id", *base)[1] == "7\n"
    assert run(capsys, "query", "id", *base, "--format", "json")[1] == "7\n"
    assert run(capsys, "query", "basename(zone)", *base)[1] == "us-central1-a\n"
    assert (
        run(capsys, "query", "basename(zone)", *base, "--format", "json")[1]
        == '"us-central1-a"\n'
    )
    assert (
        run(capsys, "query", "tags", *base, "--format", "json")[1]
        == '[\n  "a",\n  "b"\n]\n'
    )
    out = run(capsys, "raw", *base, "--format", "json")[1]
    assert json.loads(out)["id"] == 7


def test_cli_raw_json_quotes_a_text_document(imds, capsys):
    imds.add("PUT", "http://169.254.169.254/latest/api/token", "tok")
    imds.add("GET", "http://169.254.169.254/latest/meta-data/hostname", "h-1")
    args = ("raw", "--provider", "amazon", "--document", "hostname")
    assert run(capsys, *args)[1] == "h-1\n"
    assert run(capsys, *args, "--format", "json")[1] == '"h-1"\n'


@pytest.mark.parametrize(
    ("argv", "message"),
    [
        (["get", "zone", "--format", "yaml"], "expected text, json or xml, got 'yaml'"),
        (["query", "x", "--format", "xml"], "expected text or json, got 'xml'"),
        (["raw", "--format", "xml"], "expected text or json, got 'xml'"),
        (["keys", "--format", ""], "expected text, json or xml, got ''"),
    ],
)
def test_cli_rejects_unknown_formats(capsys, argv, message):
    with pytest.raises(SystemExit) as info:
        cli.main(argv)
    assert info.value.code == 2
    assert message in capsys.readouterr().err


def test_provider_command_has_no_format_option(capsys):
    with pytest.raises(SystemExit) as info:
        cli.main(["provider", "--format", "json"])
    assert info.value.code == 2
    capsys.readouterr()
