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

"""The gcemetadata command: output, options, errors and the old tool.

The expected output of the default dump is what the old gcemetadata tool wrote
on a real instance (the options and their order are those of that instance,
the values are made up). ``test_matches_the_old_tool`` runs the old tool itself
against the same fake server, if its checkout is there, see
``old_gcemetadata.py``.
"""

import copy
import re
from pathlib import Path

import pytest

import cloud_metadata
import gce_fake
import old_gcemetadata
from cloud_metadata import _http
from cloud_metadata.compat import _gce as gcemetadata_api
from cloud_metadata.compat import gcemetadata

FIXTURES = Path(__file__).parent / "fixtures" / "gcemetadata"
DUMP = (FIXTURES / "dump.txt").read_text(encoding="utf-8")
DUMP_XML = (FIXTURES / "dump.xml").read_text(encoding="utf-8")
# The options of a real instance, in the order that its default dump printed.
REAL_ORDER = [
    "enable-guest-attributes",
    "ssh-keys",
    "cpu-platform",
    "mds-client-certificate",
    "description",
    "device-name",
    "index",
    "interface",
    "mode",
    "type",
    "sshable",
    "ecdsa-sha2-nistp256",
    "ssh-ed25519",
    "ssh-rsa",
    "hostname",
    "id",
    "identity-uuid",
    "image",
    "id",
    "machine-type",
    "maintenance-event",
    "name",
    "external-ip",
    "type",
    "dns-servers",
    "gateway",
    "ip",
    "mac",
    "mtu",
    "network",
    "nic-type",
    "subnetmask",
    "target-instance-ips",
    "preempted",
    "remaining-cpu-time",
    "automatic-restart",
    "on-host-maintenance",
    "preemptible",
    "aliases",
    "email",
    "identity",
    "scopes",
    "token",
    "max-duration",
    "request-timestamp",
    "stop-state",
    "target-state",
    "tags",
    "upcoming-maintenance",
    "drift-token",
    "zone",
    "VmDnsSetting",
    "enable-guest-attributes",
    "enable-osconfig",
    "google-compute-default-data-protection",
    "google-compute-default-region",
    "osconfig-poll-interval",
    "ssh-keys",
    "numeric-project-id",
    "project-id",
]


@pytest.fixture
def serve(monkeypatch):
    """Return a function that starts a fake server and returns it."""

    def start(tree=None, versions=("v1",), *, down=False, overrides=None):
        fake = gce_fake.FakeGce(tree, versions, down=down, overrides=overrides)
        monkeypatch.setattr(_http, "_OPENER", fake)
        return fake

    return start


@pytest.fixture
def gce(serve):
    """The fake server with the tree of a real instance."""
    return serve()


@pytest.fixture
def run(capsys):
    """Return a function that runs the command and returns what it printed."""

    def call(*argv):
        code = gcemetadata.main(list(argv))
        out, err = capsys.readouterr()
        return out, err, code

    return call


def with_tree(**changes):
    """Return the tree of the real instance with some leaves changed or added."""
    tree = gce_fake.load_tree()
    for path, value in changes.items():
        tree[path.replace("__", "/")] = value
    return tree


# --- the default dump -----------------------------------------------------------


def test_default_dump_is_what_the_old_tool_printed(gce, run):
    assert run() == (DUMP, "", 0)


def test_default_dump_has_the_options_of_a_real_instance_in_order(gce, run):
    out = run()[0]
    names = re.findall(r"^([A-Za-z][\w.-]*): ", out, re.MULTILINE)
    inside_values = {"encrypted_credentials", "duplicate", "encrypted_seed"}
    names = [n for n in names if n not in inside_values | {"public_area"}]
    names = [n for n in names if n != "key_import_blob"]
    assert names == REAL_ORDER


def test_xml_dump_is_what_the_old_tool_printed(gce, run):
    assert run("-x") == (DUMP_XML, "", 0)
    assert run("--xml") == (DUMP_XML, "", 0)


def test_dump_keeps_the_quirks_of_the_old_tool(gce, run):
    out = run()[0]
    # The license id is printed for the id of the instance, and the type of the
    # disk for the type of the network interface.
    assert out.count("id: 5422776498422280384\n") == 2
    assert "1234567890123456789" not in out
    assert "external-ip: 203.0.113.30\ntype: PERSISTENT\n" in out


def test_dump_does_not_strip_values(gce, run):
    out = run()[0]
    assert "dns-servers: 169.254.169.254\n\ngateway" in out
    assert "aliases: default\n\nemail" in out
    assert (
        "ssh-keys: bob:ssh-rsa AAAAB3NzaC1yc2EAAAADAQABAAACAQCexample bob\ncarol:"
        in out
    )


def test_dump_says_unavailable_for_empty_values(gce, run):
    out = run()[0]
    for name in ("description", "max-duration", "request-timestamp"):
        assert f"{name}: unavailable\n" in out
    assert "target-instance-ips: unavailable\n" in out
    assert "tags: []\n" in out
    assert "drift-token: 0\n" in out


def test_dump_asks_for_a_token_for_the_audience_none(gce, run):
    out = run()[0]
    query = "audience=None&format=standard&licenses=FALSE"
    assert f"identity: fake.jwt.{query}\n" in out
    assert any(url.endswith(f"/identity?{query}") for url in gce.calls)


def test_dump_to_a_file(gce, run, tmp_path):
    path = tmp_path / "dump"
    assert run("-o", str(path)) == ("", "", 0)
    assert path.read_text(encoding="utf-8") == DUMP
    xml = tmp_path / "dump.xml"
    assert run("-x", "-o", str(xml)) == ("", "", 0)
    assert xml.read_text(encoding="utf-8") == DUMP_XML
    other = tmp_path / "other"
    assert run("--output", str(other), "--xml") == ("", "", 0)
    assert other.read_text(encoding="utf-8") == DUMP_XML


def test_dump_to_a_file_that_cannot_be_written(gce, run, tmp_path):
    path = tmp_path / "missing" / "dump"
    out, err, code = run("-o", str(path))
    assert (out, code) == ("", 1)
    assert err == f'Could not write file "{path}"\n'


def test_dump_goes_on_when_a_number_is_not_there(serve, run):
    # The crawl sees the disk, and the list of disks that the dump asks for
    # later does not have it.
    fake = serve()
    original = fake.answer
    seen = []

    def answer(url):
        if url.endswith("/instance/disks/"):
            seen.append(url)
            if len(seen) > 1:
                return ""
        return original(url)

    fake.answer = answer
    out, err, code = run()
    assert code == 0
    assert 'Requested device "0" not available for query' in err
    assert "device-name: example-vm" not in out
    assert "name: example-vm\n" in out


# --- querying options ------------------------------------------------------------


@pytest.mark.parametrize(
    ("argv", "out"),
    [
        (("-q", "instance", "--name"), "example-vm\n"),
        (
            ("--query", "instance", "--name", "--zone"),
            "example-vm\nprojects/123456789012/zones/us-west1-a\n",
        ),
        (
            ("-q", "project", "--project-id", "--numeric-project-id"),
            "example-project\n123456789012\n",
        ),
        (("-q", "instance", "--id"), "1234567890123456789\n"),
        (("-q", "instance", "--description"), "unavailable\n"),
        (("-q", "instance", "--tags"), "[]\n"),
        (("-q", "instance", "--dns-servers"), None),
        (("-q", "instance", "--nam"), "example-vm\n"),
        (("-q", "instance"), ""),
        (("-q", "instance/", "--name"), "example-vm\n"),
        (("--name", "-q", "instance"), "example-vm\n"),
    ],
)
def test_query_prints_the_bare_values(gce, run, argv, out):
    stdout, stderr, code = run(*argv)
    assert (stderr, code) == ("", 0)
    if out is not None:
        assert stdout == out


def test_the_last_category_is_the_one_that_is_asked(gce, run):
    out, err, code = run(
        "-q", "instance", "--zone", "--query", "project", "--project-id"
    )
    assert (out, code) == ("unavailable\nexample-project\n", 0)
    assert err == 'Error: No query path for option "zone", please file a bug\n'


def test_query_does_not_strip(gce, run):
    assert run("-q", "instance", "--dns-servers")[0] == "169.254.169.254\n\n"
    assert run("-q", "instance", "--scopes")[0].endswith("devstorage.read_only\n\n")


def test_query_with_a_file_prefixes_the_names(gce, run, tmp_path):
    path = tmp_path / "out"
    assert run("-q", "instance", "--name", "--id", "-o", str(path)) == ("", "", 0)
    assert path.read_text() == "name: example-vm\nid: 1234567890123456789\n"
    assert run("-q", "instance", "-o", str(path), "--name", "-x") == ("", "", 0)
    assert path.read_text() == "<name>example-vm</name>\n"


def test_query_with_a_file_that_cannot_be_written(gce, run, tmp_path):
    path = tmp_path / "missing" / "out"
    out, err, code = run("-q", "instance", "--name", "-o", str(path))
    assert (out, code) == ("", 1)
    assert err == f'Unable to open file "{path}" for writing\n'


def test_xml_is_not_escaped_as_in_the_old_tool(serve, run):
    serve(with_tree(instance__name="a<b&c>d"))
    assert run("-q", "instance", "-x", "--name")[0] == "<name>a<b&c>d</name>\n"
    assert run("-q", "instance", "--name")[0] == "a<b&c>d\n"


def test_numbered_entries_need_their_number_to_win(gce, run):
    # "id" is the instance and a license, "type" a disk and an access config.
    assert run("-q", "instance", "--id")[0] == "1234567890123456789\n"
    assert (
        run("-q", "instance", "--licenseid", "0", "--id")[0] == "5422776498422280384\n"
    )
    # The number is set when the options are read, so the first "id" is the
    # license. The second one is the instance, as the first was already shown.
    assert run("-q", "instance", "--id", "--licenseid", "0", "--id")[0] == (
        "5422776498422280384\n1234567890123456789\n"
    )
    assert run("-q", "instance", "--diskid", "0", "--type")[0] == "PERSISTENT\n"
    # A disk is looked at before a network interface, so its type is shown.
    assert run("-q", "instance", "--netid", "0", "--type")[0] == "PERSISTENT\n"
    assert run("-q", "instance", "--netid", "0", "--ip", "--external-ip")[0] == (
        "10.240.0.64\n203.0.113.30\n"
    )


def test_directories_print_their_numbers(gce, run):
    assert run("-q", "instance", "--disks", "--licenses", "--network-interfaces")[
        0
    ] == ("['0']\n['0']\n['0']\n")
    assert run("-q", "instance", "-x", "--disks")[0] == "<disks>['0']</disks>\n"


def test_attributes_of_the_instance_and_of_the_project_differ(gce, run):
    assert run("-q", "instance", "--ssh-keys")[0].startswith("alice:")
    assert run("-q", "project", "--ssh-keys")[0].startswith("bob:")


def test_the_token_is_a_leaf(gce, run):
    assert run("-q", "instance", "--token")[0].startswith('{"access_token"')


def test_a_name_that_is_not_in_the_category_is_unavailable(gce, run):
    out, err, code = run("-q", "project", "--name")
    assert (out, code) == ("unavailable\n", 0)
    assert err == 'Error: No query path for option "name", please file a bug\n'


# --- identity ----------------------------------------------------------------------


def test_identity_uses_the_audience_and_the_defaults(gce, run):
    out, err, code = run("-q", "instance", "--identity", "https://example.com/a b")
    assert (out, err, code) == (
        "fake.jwt.audience=https%3A%2F%2Fexample.com%2Fa%20b"
        "&format=standard&licenses=FALSE\n",
        "",
        0,
    )


def test_identity_with_format_and_licenses(gce, run):
    out = run(
        "-q", "instance", "--identity-licenses", "TRUE", "--identity", "aud",
        "--identity-format", "full",
    )[0]  # fmt: skip
    assert out == "fake.jwt.audience=aud&format=full&licenses=TRUE\n"


def test_identity_without_a_token_is_unavailable(serve, run):
    fake = serve()
    original = fake.answer
    fake.answer = lambda url: None if "/identity?" in url else original(url)
    assert run("-q", "instance", "--identity", "aud") == ("unavailable\n", "", 0)


def test_identity_is_not_asked_for_without_the_option(gce, run):
    run("-q", "instance", "--name")
    assert not any("/identity?" in url for url in gce.calls)


def test_identity_needs_a_value(gce, run):
    assert run("-q", "instance", "--identity", "") == (
        "",
        "--identity argument must have a value\n",
        1,
    )


@pytest.mark.parametrize(
    ("option", "values"),
    [
        ("--identity-format", "['full', 'standard']"),
        ("--identity-licenses", "['TRUE', 'FALSE']"),
    ],
)
def test_identity_options_check_their_values(gce, run, option, values):
    out, err, code = run("-q", "instance", option, "bogus")
    assert (out, code) == ("", 1)
    assert err == f'{option} possible values: "{values}"\n'


@pytest.fixture
def no_identity(serve):
    tree = gce_fake.load_tree()
    for key in [k for k in tree if k.endswith(("/identity", "/token"))]:
        del tree[key]
    return serve(tree)


def test_identity_options_need_an_instance_that_has_identity(no_identity, run):
    for option in ("--identity-format", "--identity-licenses"):
        out, err, code = run("-q", "instance", option, "full")
        assert (out, err, code) == (
            "",
            "Unable to access instance identity information\n",
            1,
        )
    out, err, code = run("-q", "instance", "--identity", "aud")
    assert code == 1
    assert err.startswith("Error: option --identity ")


# --- usage and errors -----------------------------------------------------------------


def test_help_lists_the_options_of_the_server(gce, run):
    out, err, code = run("-h")
    assert (err, code) == ("", 0)
    assert out.startswith(
        "Syntax: gcemetadata [--options]\nQuery and display GCE metadata"
    )
    for line in (
        "    --query project\n        --VmDnsSetting\n",
        "    --query instance\n        --enable-guest-attributes\n",
        "        --disks\n            --diskid 0\n                --device-name\n",
        "        --network-interfaces\n            --netid 0\n                --external-ip\n",
        "        --licenses\n            --licenseid 0\n                --id\n",
        "        --identity VALUE\n",
        "    General options:\n",
    ):
        assert line in out
    assert out.count("--disks\n") == 1
    assert out.count("--network-interfaces\n") == 1
    for flag in (
        "-a, --api",
        "--listapis",
        "--output",
        "--xml",
        "--subnetid",
        "--identity-licenses",
    ):
        assert flag in out


def test_help_shows_the_subnets_of_a_network_interface(serve, run):
    serve(
        with_tree(**{"instance__network-interfaces__0__access-configs__1__type": "X"})
    )
    out = run("--help")[0]
    assert "            --netid 0\n" in out
    assert "                --subnetid 1\n                        --type\n" in out


def test_a_mistake_prints_the_error_and_the_usage_to_stderr(gce, run):
    out, err, code = run("-q", "instance", "--bogus")
    assert (out, code) == ("", 1)
    assert err.startswith("Error: option --bogus not recognized\nSyntax: gcemetadata")
    assert "--query instance" in err


def test_a_category_that_does_not_exist(gce, run):
    out, err, code = run("-q", "bogus", "--name")
    assert (out, code) == ("", 1)
    assert err.startswith(
        "Error: Query option \"bogus/\" invalid, must be one of ['project/', 'instance/']\n"
    )
    assert run("-q", "", "--name")[2] == 1


def test_the_query_option_is_needed(gce, run):
    assert run("--name") == ("", "The use of --query is required.\n", 1)
    assert run("--name", "-x") == ("", "The use of --query is required.\n", 1)


@pytest.mark.parametrize(
    ("argv", "message"),
    [
        (
            ("--diskid", "9"),
            "Requested device \"9\" not available for query. Available disks: ['0']",
        ),
        (
            ("--licenseid", "9"),
            "Requested license \"9\" not available for query.  Available license: ['0']",
        ),
        (
            ("--netid", "9"),
            "Requested device \"9\" not available for query. Available network interfaces: ['0']",
        ),
        (
            ("--subnetid", "1"),
            'When specifying the subnet the network device to query must also be specified with "--netid"',
        ),
    ],
)
def test_a_number_that_is_not_there(gce, run, argv, message):
    out, err, code = run("-q", "instance", *argv)
    assert (out, code) == ("", 1)
    assert err.startswith(f"Error: {message}\nSyntax: gcemetadata")


def test_a_subnet_that_is_not_there_is_unavailable(gce, run):
    out, err, code = run("-q", "instance", "--netid", "0", "--subnetid", "5", "--ip")
    assert (out, code) == ("unavailable\n", 0)
    assert err == 'Error: No query path for option "ip", please file a bug\n'


def test_access_configs_after_the_first_are_subnets(serve, run):
    serve(
        with_tree(
            **{
                "instance__network-interfaces__0__access-configs__1__external-ip": "198.51.100.7",
                "instance__network-interfaces__0__access-configs__1__type": "ONE_TO_ONE_NAT",
            }
        )
    )
    assert run("-q", "instance", "--netid", "0", "--external-ip")[0] == "203.0.113.30\n"
    assert run("-q", "instance", "--netid", "0", "--subnetid", "1", "--external-ip")[
        0
    ] == ("198.51.100.7\n")


def test_numbers_of_ten_and_more_are_not_mixed_up(serve, run):
    tree = gce_fake.load_tree()
    for number in range(12):
        tree[f"instance/disks/{number}/device-name"] = f"disk-{number}"
    serve(tree)
    assert run("-q", "instance", "--diskid", "10", "--device-name")[0] == "disk-10\n"
    assert run("-q", "instance", "--diskid", "1", "--device-name")[0] == "disk-1\n"
    assert run("-q", "instance", "--diskid", "11", "--device-name")[0] == "disk-11\n"


def test_a_service_account_with_a_digit_in_front_is_not_a_number(serve, run):
    account = "123456-compute@developer.gserviceaccount.com"
    tree = gce_fake.load_tree()
    tree[f"instance/service-accounts/{account}/email"] = account
    tree[f"instance/service-accounts/{account}/scopes"] = "scope-of-the-account\n"
    serve(tree)
    assert run("-q", "instance", "--email")[0] == account + "\n"
    assert run("-q", "instance", "--scopes")[0] == "scope-of-the-account\n\n"
    assert run("-q", "instance", "--identity", "a")[0].startswith("fake.jwt.")


def test_the_last_service_account_wins_for_a_name_that_both_have(serve, run):
    tree = gce_fake.load_tree()
    tree["instance/service-accounts/default/email"] = "first"
    serve(tree)
    # The account that is listed after "default" has its own email.
    assert run("-q", "instance", "--email")[0] != "first\n"


# --- API versions and the server -----------------------------------------------------------


def test_list_the_api_versions(serve, run):
    serve(versions=("v1", "beta"))
    assert run("-l") == ("Available APIs:\n    v1\n    beta\n", "", 0)
    assert run("--listapis")[0] == "Available APIs:\n    v1\n    beta\n"


def test_an_api_version_changes_the_paths(serve, run):
    fake = serve(versions=("v1", "beta"))
    assert run("-a", "beta", "-q", "instance", "--name")[0] == "example-vm\n"
    assert fake.calls
    asked = [u for u in fake.calls if not u.endswith("/computeMetadata")]
    assert asked
    assert all("/computeMetadata/beta/" in url for url in asked)
    fake.calls.clear()
    assert run("--api", "beta", "-q", "instance", "--name")[2] == 0
    assert run("--api=beta", "-q", "instance", "--name")[2] == 0
    assert run("-q", "instance", "--name", "-a", "beta")[2] == 0
    asked = [u for u in fake.calls if not u.endswith("/computeMetadata")]
    assert all("/computeMetadata/beta/" in url for url in asked)


def test_an_api_version_that_the_server_does_not_have(gce, run):
    assert run("-a", "v9", "-q", "instance", "--name") == (
        "",
        'Given API version "v9" not available\n',
        1,
    )


def test_an_api_option_without_a_version(gce, run):
    for argv in (("-a",), ("-q", "instance", "--api")):
        out, err, code = run(*argv)
        assert (out, err, code) == ("", f"option {argv[-1]} requires an argument\n", 1)


def test_an_empty_api_version_means_the_default(gce, run):
    assert run("-a", "", "-q", "instance", "--name")[0] == "example-vm\n"


def test_the_server_cannot_be_reached(serve, run):
    serve(down=True)
    assert run() == ("", "Could not connect to: metadata.google.internal\n", 1)
    assert run("-q", "instance", "--name")[2] == 1
    assert run("-h")[2] == 1


def test_a_server_without_a_list_of_versions(serve, run):
    serve(versions=())
    assert run("-q", "instance", "--name") == (
        "",
        'Given API version "v1" not available\n',
        1,
    )


def test_every_request_has_the_header_and_the_timeout(gce, run):
    run()
    assert gce.headers
    assert all(h == {"metadata-flavor": "Google"} for h in gce.headers)
    assert set(gce.timeouts) == {5.0}


def test_the_version_is_the_one_of_the_package(gce, run):
    expected = f"{cloud_metadata.__version__}\n"
    assert run("-v") == (expected, "", 0)
    assert run("--version") == (expected, "", 0)
    assert run("-q", "instance", "--version")[0] == expected


def test_the_version_does_not_need_the_server(serve, run):
    serve(down=True)
    assert run("-v") == (f"{cloud_metadata.__version__}\n", "", 0)
    assert run("--version")[2] == 0


def test_the_arguments_come_from_the_command_line(gce, capsys, monkeypatch):
    monkeypatch.setattr("sys.argv", ["gcemetadata", "-q", "instance", "--name"])
    assert gcemetadata.main() == 0
    assert capsys.readouterr().out == "example-vm\n"


def test_no_options_with_a_query_that_asks_for_nothing(gce, run):
    assert run("-q", "project") == ("", "", 0)


def test_tree_without_identity_still_dumps(no_identity, run):
    out, err, code = run()
    assert (err, code) == ("", 0)
    assert not re.search(r"^(identity|token): ", out, re.MULTILINE)
    assert "name: example-vm\n" in out


def test_an_empty_category_is_dumped_as_nothing(serve, run):
    tree = {
        k: v for k, v in gce_fake.load_tree().items() if not k.startswith("project/")
    }
    serve(tree)
    out, _, code = run()
    assert code == 0
    assert "project-id" not in out
    assert "name: example-vm\n" in out


def test_a_directory_without_entries_is_not_an_option(serve, run):
    tree = {k: v for k, v in gce_fake.load_tree().items() if "/disks/" not in k}
    serve(tree)
    _, err, code = run("-q", "instance", "--disks")
    assert code == 1
    assert "option --disks not recognized" in err


# --- odd servers ---------------------------------------------------------------------------


def test_a_server_that_has_no_listing_of_versions(serve, run):
    serve(overrides={"": None})
    assert run("-q", "instance", "--name") == (
        "",
        'Given API version "v1" not available\n',
        1,
    )


def test_listing_the_versions_when_the_server_stops_answering(serve, run):
    fake = serve()
    original = fake.answer
    seen = []

    def answer(url):
        if url.endswith("/computeMetadata"):
            seen.append(url)
            if len(seen) > 1:
                return None
        return original(url)

    fake.answer = answer
    assert run("-l") == ("No APIs available\n", "", 0)


def test_an_empty_directory_is_not_an_option(serve, run):
    tree = gce_fake.load_tree()
    listing = gce_fake.FakeGce(tree).listing("instance") + "emptydir/\n"
    serve(tree, overrides={"instance": listing, "instance/emptydir": "\n"})
    assert run() == (DUMP, "", 0)


def test_a_stray_leaf_in_a_directory_of_numbers(serve, run):
    tree = gce_fake.load_tree()
    tree["instance/disks/stray"] = "x"
    serve(tree)
    assert run("-q", "instance", "--diskid", "0", "--type")[0] == "PERSISTENT\n"
    assert run("-q", "instance", "--diskid", "stray", "--type")[2] == 0
    out, _, code = run()
    assert code == 0
    assert "device-name: example-vm\n" in out
    assert "--diskid stray" in run("-h")[0]


def test_a_numbered_directory_that_is_not_a_disk_or_an_interface(serve, run):
    tree = gce_fake.load_tree()
    tree["instance/extra/0/bar"] = "value"
    serve(tree)
    _, err, code = run()
    assert code == 0
    assert 'Requested device "bar" not available for query' in err
    assert "--bar" in run("-h")[0]


def test_the_tree_does_not_go_on_for_ever(serve):
    # Every directory below the instance has a directory in it.
    fake = serve()
    original = fake.answer
    fake.answer = lambda url: "a/\n" if "/instance/" in url else original(url)
    meta = gcemetadata_api.GCEMetadata()
    assert meta.get_api_map()["instance/"] is not None
    assert len(fake.calls) < 100


def test_an_option_that_the_tree_does_not_have(gce):
    meta = gcemetadata_api.GCEMetadata()
    assert meta.get("nope") is None
    meta.query_all_sub_options(on_off=False)
    assert not meta.query_disk_data


# --- the old tool ---------------------------------------------------------------------------------

BIG = gce_fake.load_tree()
BIG.update(
    {
        "instance/disks/1/device-name": "second-disk",
        "instance/disks/1/index": "1",
        "instance/disks/1/mode": "READ_ONLY",
        "instance/disks/1/type": "SCRATCH",
        "instance/licenses/1/id": "999",
        "instance/network-interfaces/1/access-configs/0/external-ip": "198.51.100.9",
        "instance/network-interfaces/1/access-configs/0/type": "ONE_TO_ONE_NAT",
        "instance/network-interfaces/1/access-configs/1/external-ip": "198.51.100.10",
        "instance/network-interfaces/1/access-configs/1/type": "ONE_TO_ONE_NAT",
        "instance/network-interfaces/1/ip": "10.240.1.5",
        "instance/network-interfaces/1/mac": "42:01:0a:f0:01:05",
        "instance/network-interfaces/0/access-configs/1/external-ip": "198.51.100.7",
        "instance/network-interfaces/0/access-configs/1/type": "ONE_TO_ONE_NAT",
        "instance/service-accounts/123-compute@developer.gserviceaccount.com/email": "123-compute@developer.gserviceaccount.com",
        "instance/service-accounts/123-compute@developer.gserviceaccount.com/scopes": "s\n",
    }
)
SAME = [
    (),
    ("-x",),
    ("-q", "instance", "--name"),
    ("-q", "instance", "--name", "--zone", "--id"),
    ("--query", "project", "--project-id", "--numeric-project-id", "--ssh-keys"),
    ("-q", "instance", "--ssh-keys", "--enable-guest-attributes"),
    ("-q", "instance", "--licenseid", "0", "--id"),
    ("-q", "instance", "--id", "--licenseid", "0", "--id", "--id"),
    ("-q", "instance", "--diskid", "0", "--type", "--index"),
    ("-q", "instance", "--diskid", "0", "--type", "--netid", "0", "--type"),
    ("-q", "instance", "--netid", "0", "--type", "--external-ip", "--ip", "--mac"),
    ("-q", "instance", "--disks", "--licenses", "--network-interfaces"),
    ("-q", "instance", "-x", "--disks", "--name"),
    ("-q", "instance", "--description", "--tags", "--dns-servers", "--scopes"),
    ("-q", "instance", "--mds-client-certificate", "--sshable", "--ssh-rsa"),
    ("-q", "instance", "--token", "--email", "--aliases"),
    ("-q", "instance", "--identity", "aud"),
    ("-q", "instance", "--identity", "aud", "--identity-format", "full"),
    ("-q", "instance", "--identity-licenses", "TRUE", "--identity", "aud"),
    ("-q", "instance", "-x", "--name", "--id", "--token"),
    ("-q", "instance", "--name", "-o", "{out}"),
    ("-q", "instance", "-x", "-o", "{out}", "--name", "--zone"),
    ("-x", "-o", "{out}"),
    ("-o", "{out}"),
    ("-o", "{out}", "-x"),
    ("-q", "instance"),
    ("-q", "project"),
    ("-q", "instance", "--nam", "--zon"),
    ("-l",),
    ("-a", "v1", "-q", "instance", "--name"),
    ("--api", "v1", "-q", "instance", "--name"),
    ("-a", "v9", "-q", "instance", "--name"),
    ("-q", "instance", "--identity", ""),
    ("-q", "instance", "--identity-format", "bogus"),
    ("-q", "instance", "--identity-licenses", "bogus"),
]


# These need the second disk, license and network interface of BIG.
BIG_ONLY = [
    ("-q", "instance", "--licenseid", "1", "--id", "--licenseid", "0", "--id"),
    ("-q", "instance", "--diskid", "1", "--type", "--device-name", "--mode"),
    ("-q", "instance", "--netid", "1", "--ip", "--mac", "--type"),
    ("-q", "instance", "--netid", "1", "--external-ip"),
    ("-q", "instance", "--netid", "0", "--subnetid", "1", "--external-ip"),
    ("-q", "instance", "--netid", "1", "--subnetid", "0", "--external-ip"),
    ("-q", "instance", "--netid", "0", "--1"),
    ("-q", "instance", "--netid", "1", "--0"),
]
CASES = [(argv, "real") for argv in SAME] + [
    (argv, tree) for argv in SAME + BIG_ONLY for tree in ("big",)
]


@pytest.mark.skipif(
    not old_gcemetadata.available(), reason="the old gcemetadata checkout is not here"
)
@pytest.mark.parametrize(
    ("argv", "tree"),
    CASES,
    ids=lambda value: (
        value if isinstance(value, str) else " ".join(value) or "no options"
    ),
)
def test_matches_the_old_tool(serve, capsys, tmp_path, argv, tree):
    data = gce_fake.load_tree() if tree == "real" else copy.deepcopy(BIG)
    fake = serve(data)
    old_file, new_file = tmp_path / "old", tmp_path / "new"
    old_out, old_err, old_code = old_gcemetadata.run_old(
        [a.replace("{out}", str(old_file)) for a in argv], fake
    )
    code = gcemetadata.main([a.replace("{out}", str(new_file)) for a in argv])
    out, err = capsys.readouterr()
    new_out, new_err = out, err
    assert (new_out, new_err, code) == (old_out, old_err, old_code)
    assert old_file.exists() == new_file.exists()
    if old_file.exists():
        assert new_file.read_text() == old_file.read_text()


@pytest.mark.skipif(
    not old_gcemetadata.available(), reason="the old gcemetadata checkout is not here"
)
def test_the_old_tool_crashed_where_this_one_reports_an_error(serve, run):
    fake = serve()
    argv = ["-q", "project", "--zone"]
    _, old_err, old_code = old_gcemetadata.run_old(argv, fake)
    assert old_code == 1
    assert "AttributeError" in old_err
    assert run(*argv) == (
        "unavailable\n",
        'Error: No query path for option "zone", please file a bug\n',
        0,
    )


@pytest.mark.skipif(
    not old_gcemetadata.available(), reason="the old gcemetadata checkout is not here"
)
def test_the_old_tool_wrote_its_messages_to_stdout(serve, run):
    fake = serve()
    old_out, old_err, old_code = old_gcemetadata.run_old(["--name"], fake)
    assert (old_out, old_err, old_code) == (
        "The use of --query is required.\n",
        "",
        1,
    )
    assert run("--name") == ("", "The use of --query is required.\n", 1)
