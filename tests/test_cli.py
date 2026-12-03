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

import json
import os
import subprocess
import sys

import pytest

import cloud_metadata
from cloud_metadata import cli, registry
from cloud_metadata.providers._spec import Document, Probe, ProviderSpec

BASE = "http://fake.test"


@pytest.fixture
def cloud(imds, monkeypatch, tmp_path):
    """A fake provider that is detected through DMI."""
    spec = ProviderSpec(
        name="fakecloud",
        dmi_match=("fakecloud",),
        probes=(Probe("/probe"),),
        base_urls=(BASE,),
        documents={
            "instance": Document("/instance", "json"),
            "hostname": Document("/hostname", "text"),
        },
        keys={
            "region": ("instance", "region"),
            "instance-id": ("instance", "id"),
            "public-ipv4": ("instance", "ip"),
        },
    )
    monkeypatch.setattr(registry, "_registry", {})
    monkeypatch.setattr(registry, "_callbacks", list(registry._callbacks))
    registry.register(spec)
    (tmp_path / "sys_vendor").write_text("FakeCloud Inc")
    monkeypatch.setenv("DMI_DIR_PATH", str(tmp_path))
    monkeypatch.delenv("CLOUD_METADATA_PROVIDER", raising=False)
    imds.add("GET", f"{BASE}/probe", "ok")
    imds.add(
        "GET",
        f"{BASE}/instance",
        '{"id": "i-1", "region": "r-1", "ip": "", "n": 3, "tags": ["a", "b"],'
        ' "zone": "projects/1/zones/us-east1-b"}',
    )
    imds.add("GET", f"{BASE}/hostname", "host-1\n")
    return imds


def run(capsys, *argv):
    code = cli.main(list(argv))
    out, err = capsys.readouterr()
    return code, out, err


def test_provider_prints_bare_name(cloud, capsys):
    assert run(capsys, "provider") == (0, "fakecloud\n", "")


def test_provider_not_detected_exits_2(imds, capsys, monkeypatch, tmp_path):
    monkeypatch.setattr(registry, "_registry", {})
    monkeypatch.setenv("DMI_DIR_PATH", str(tmp_path))
    monkeypatch.delenv("CLOUD_METADATA_PROVIDER", raising=False)
    code, out, err = run(capsys, "provider")
    assert code == 2
    assert out == ""
    assert err.startswith("cloud-metadata: error: could not detect")


def test_keys_lists_one_per_line(cloud, capsys):
    assert run(capsys, "keys") == (0, "instance-id\nregion\npublic-ipv4\n", "")


def test_keys_uses_env_override(imds, capsys, monkeypatch):
    monkeypatch.setenv("CLOUD_METADATA_PROVIDER", "oracle")
    code, out, _ = run(capsys, "keys")
    assert code == 0
    assert "private-ipv4" in out.split()
    assert "public-ipv4" not in out.split()
    assert imds.count() == 0


def test_command_is_required(capsys):
    with pytest.raises(SystemExit) as info:
        cli.main([])
    assert info.value.code == 2
    assert "required" in capsys.readouterr().err


def test_unknown_command_is_a_usage_error(capsys):
    with pytest.raises(SystemExit) as info:
        cli.main(["frobnicate"])
    assert info.value.code == 2


def test_help_lists_commands(capsys):
    with pytest.raises(SystemExit) as info:
        cli.main(["--help"])
    assert info.value.code == 0
    out = capsys.readouterr().out
    assert "provider" in out
    assert "keys" in out


def test_version_prints_the_package_version_on_stdout(capsys):
    with pytest.raises(SystemExit) as info:
        cli.main(["--version"])
    assert info.value.code == 0
    captured = capsys.readouterr()
    assert captured.out == f"cloud-metadata {cloud_metadata.__version__}\n"
    assert captured.err == ""


def test_version_needs_no_command_and_no_network(imds, capsys):
    with pytest.raises(SystemExit) as info:
        cli.main(["--vers"])
    assert info.value.code == 0
    assert capsys.readouterr().out.startswith("cloud-metadata ")
    assert imds.calls == []


def test_help_mentions_version(capsys):
    with pytest.raises(SystemExit):
        cli.main(["--help"])
    assert "--version" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("error", "code"),
    [
        (cli.ProviderNotDetected("x"), 2),
        (cli.DocumentNotFound("x"), 2),
        (cli.InvalidExpression("x"), 2),
        (cli.KeyNotAvailable("x"), 3),
        (cli.MetadataUnavailable("x"), 4),
        (cli.CloudMetadataError("x"), 1),
    ],
)
def test_exit_code(error, code):
    assert cli.exit_code(error) == code


def test_provider_and_keys_do_not_load_jmespath():
    env = {**os.environ, "CLOUD_METADATA_PROVIDER": "amazon"}
    code = (
        "import sys\n"
        "from cloud_metadata import cli\n"
        "assert cli.main(['provider']) == 0\n"
        "assert cli.main(['keys']) == 0\n"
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
    assert result.stdout.split() == ["amazon", *result.stdout.split()[1:]]


def test_get_prints_bare_value(cloud, capsys):
    assert run(capsys, "get", "region") == (0, "r-1\n", "")


def test_get_works_in_shell_substitution_style(cloud, capsys):
    code, out, _ = run(capsys, "get", "instance-id")
    assert code == 0
    assert out.splitlines() == ["i-1"]


def test_get_unmapped_key_exits_3(cloud, capsys):
    code, out, err = run(capsys, "get", "zone")
    assert code == 3
    assert out == ""
    assert err == "cloud-metadata: error: fakecloud: key 'zone' is not available\n"


def test_get_empty_value_exits_3(cloud, capsys):
    code, out, err = run(capsys, "get", "public-ipv4")
    assert code == 3
    assert out == ""
    assert "no value" in err


def test_get_service_failure_exits_4(cloud, capsys):
    cloud.routes[("GET", f"{BASE}/instance")] = [(500, "")]
    code, out, err = run(capsys, "get", "region")
    assert code == 4
    assert out == ""
    assert "HTTP 500" in err


def test_get_without_provider_exits_2(imds, capsys, monkeypatch, tmp_path):
    monkeypatch.setattr(registry, "_registry", {})
    monkeypatch.setenv("DMI_DIR_PATH", str(tmp_path))
    monkeypatch.delenv("CLOUD_METADATA_PROVIDER", raising=False)
    code, out, _ = run(capsys, "get", "region")
    assert code == 2
    assert out == ""


def test_get_requires_a_key(capsys):
    with pytest.raises(SystemExit) as info:
        cli.main(["get"])
    assert info.value.code == 2
    assert "key" in capsys.readouterr().err


def test_query_string_is_printed_bare(cloud, capsys):
    assert run(capsys, "query", "region") == (0, "r-1\n", "")


def test_query_non_string_is_printed_as_json(cloud, capsys):
    assert run(capsys, "query", "n") == (0, "3\n", "")
    code, out, _ = run(capsys, "query", "tags")
    assert code == 0
    assert json.loads(out) == ["a", "b"]


def test_query_no_match_prints_null(cloud, capsys):
    assert run(capsys, "query", "nothing") == (0, "null\n", "")


def test_query_can_use_custom_functions(cloud, capsys):
    assert run(capsys, "query", "strip_zone_suffix(basename(zone))")[1] == "us-east1\n"


def test_query_document_option(cloud, capsys):
    assert run(capsys, "query", "@", "--document", "hostname") == (0, "host-1\n", "")


def test_query_invalid_expression_exits_2(cloud, capsys):
    code, out, err = run(capsys, "query", "region[")
    assert code == 2
    assert out == ""
    assert "invalid expression" in err


def test_query_unknown_document_exits_2(cloud, capsys):
    code, out, err = run(capsys, "query", "x", "--document", "nope")
    assert code == 2
    assert out == ""
    assert err == "cloud-metadata: error: unknown document 'nope'\n"


@pytest.mark.parametrize("error", [KeyError("bug"), ValueError("bug")])
def test_a_stray_key_or_value_error_is_not_reported_as_a_usage_error(
    cloud, monkeypatch, error
):
    def broken(_args):
        raise error

    monkeypatch.setattr(cli, "_provider", broken)
    with pytest.raises(type(error)):
        cli.main(["provider"])


def test_query_service_failure_exits_4(cloud, capsys):
    cloud.routes[("GET", f"{BASE}/instance")] = [(503, "")]
    assert run(capsys, "query", "region")[0] == 4


def test_query_requires_an_expression(capsys):
    with pytest.raises(SystemExit) as info:
        cli.main(["query"])
    assert info.value.code == 2


def test_raw_prints_primary_document_as_json(cloud, capsys):
    code, out, _ = run(capsys, "raw")
    assert code == 0
    assert json.loads(out)["region"] == "r-1"


def test_raw_text_document_is_printed_bare(cloud, capsys):
    assert run(capsys, "raw", "--document", "hostname") == (0, "host-1\n", "")


def test_raw_unknown_document_exits_2(cloud, capsys):
    assert run(capsys, "raw", "--document", "nope")[0] == 2


def test_raw_service_failure_exits_4(cloud, capsys):
    cloud.routes[("GET", f"{BASE}/instance")] = [(500, "")]
    assert run(capsys, "raw")[0] == 4


def test_provider_option_skips_detection(cloud, capsys):
    assert run(capsys, "get", "region", "--provider", "fakecloud") == (0, "r-1\n", "")
    assert cloud.count("GET", f"{BASE}/probe") == 0


def test_provider_option_wins_over_environment(cloud, capsys, monkeypatch):
    monkeypatch.setenv("CLOUD_METADATA_PROVIDER", "nope")
    assert run(capsys, "get", "region", "--provider", "fakecloud")[0] == 0


@pytest.mark.parametrize(
    "command",
    [["get", "region"], ["keys"], ["query", "region"], ["raw"]],
)
def test_unknown_provider_name_exits_2(cloud, capsys, command):
    code, out, err = run(capsys, *command, "--provider", "nope")
    assert code == 2
    assert out == ""
    assert "unknown provider 'nope'" in err


def test_provider_option_for_keys(imds, capsys):
    code, out, _ = run(capsys, "keys", "--provider", "microsoft")
    assert code == 0
    assert "instance-id" in out.split()
    assert imds.count() == 0


def test_provider_command_has_no_provider_option(cloud, capsys):
    with pytest.raises(SystemExit) as info:
        cli.main(["provider", "--provider", "x"])
    assert info.value.code == 2


@pytest.mark.parametrize(
    "command",
    [["provider"], ["get", "region"], ["keys"], ["query", "region"], ["raw"]],
)
def test_timeout_is_passed_to_requests(cloud, capsys, command):
    seen = []
    original = cloud.open

    def open_(req, timeout=None):
        seen.append(timeout)
        return original(req, timeout)

    cloud.open = open_
    code, _, _ = run(capsys, *command, "--timeout", "0.5")
    assert code == 0
    assert seen
    assert set(seen) == {0.5}


def test_default_timeout_is_two_seconds(cloud, capsys):
    seen = []
    original = cloud.open

    def open_(req, timeout=None):
        seen.append(timeout)
        return original(req, timeout)

    cloud.open = open_
    run(capsys, "get", "region")
    assert set(seen) == {2.0}


@pytest.mark.parametrize("value", ["0", "-1", "abc", "nan", ""])
def test_invalid_timeout_is_a_usage_error(capsys, value):
    with pytest.raises(SystemExit) as info:
        cli.main(["get", "region", "--timeout", value])
    assert info.value.code == 2
    assert "--timeout" in capsys.readouterr().err


# The exit codes in DESIGN.md section 10.
@pytest.mark.parametrize(
    ("scenario", "code"),
    [
        ("success", 0),
        ("provider-not-detected", 2),
        ("unknown-provider-name", 2),
        ("usage-error", 2),
        ("key-not-available", 3),
        ("imds-failure", 4),
    ],
)
def test_exit_code_table(cloud, capsys, monkeypatch, scenario, code):
    argv = ["get", "region"]
    if scenario == "provider-not-detected":
        monkeypatch.setattr(registry, "_registry", {})
    elif scenario == "unknown-provider-name":
        argv += ["--provider", "nope"]
    elif scenario == "usage-error":
        argv = ["get"]
    elif scenario == "key-not-available":
        argv = ["get", "zone"]
    elif scenario == "imds-failure":
        cloud.routes[("GET", f"{BASE}/instance")] = [(500, "")]
    try:
        actual = cli.main(argv)
    except SystemExit as exit_:
        actual = exit_.code
    out, err = capsys.readouterr()
    assert actual == code
    if code == 0:
        assert out == "r-1\n"
        assert err == ""
    else:
        assert out == ""
        assert err
