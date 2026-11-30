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

from cloud_metadata import detect, providers
from cloud_metadata.providers._spec import ProviderSpec

SPECS = (
    ProviderSpec(name="amazon", dmi_match=("amazon", "ec2")),
    ProviderSpec(name="microsoft", dmi_match=("microsoft", "azure")),
    ProviderSpec(name="google", dmi_match=("google",)),
)


@pytest.fixture
def dmi(tmp_path, monkeypatch):
    monkeypatch.setenv("DMI_DIR_PATH", str(tmp_path))

    def write(**files):
        for name, content in files.items():
            (tmp_path / name).write_text(content)
        return tmp_path

    return write


@pytest.mark.parametrize(
    ("files", "expected"),
    [
        ({"sys_vendor": "Amazon EC2\n"}, "amazon"),
        ({"product_name": "m5.large", "chassis_asset_tag": "ec2-abc"}, "amazon"),
        ({"sys_vendor": "Microsoft Corporation\n"}, "microsoft"),
        ({"chassis_asset_tag": "7783-7084-3265-9085-8269-3286-77"}, None),
        ({"product_name": "Google Compute Engine\n"}, "google"),
        ({"sys_vendor": "QEMU", "product_name": "Standard PC"}, None),
        ({"sys_vendor": "AMAZON"}, "amazon"),
    ],
)
def test_dmi_files_match(dmi, files, expected):
    dmi(**files)
    assert detect.check_dmi_files(SPECS) == expected


def test_azure_matches_on_asset_tag(dmi):
    dmi(sys_vendor="QEMU", chassis_asset_tag="Azure-thing")
    assert detect.check_dmi_files(SPECS) == "microsoft"


def test_missing_directory_returns_none(tmp_path, monkeypatch):
    monkeypatch.setenv("DMI_DIR_PATH", str(tmp_path / "nope"))
    assert detect.check_dmi_files(SPECS) is None


def test_unreadable_or_invalid_files_are_skipped(dmi, tmp_path):
    (tmp_path / "sys_vendor").mkdir()
    (tmp_path / "product_name").write_bytes(b"\xff\xfe\x00")
    dmi(chassis_asset_tag="Google")
    assert detect.check_dmi_files(SPECS) == "google"


def test_earlier_file_wins(dmi):
    dmi(sys_vendor="Google", product_name="Amazon EC2")
    assert detect.check_dmi_files(SPECS) == "google"


def test_registry_order_decides_within_one_value(dmi):
    dmi(sys_vendor="amazon google")
    assert detect.check_dmi_files(SPECS) == "amazon"
    assert detect.check_dmi_files(tuple(reversed(SPECS))) == "google"


def test_default_directory_is_sys_class_dmi(monkeypatch):
    monkeypatch.delenv("DMI_DIR_PATH", raising=False)
    seen = []
    real = detect.Path.read_text

    def spy(self, *args, **kwargs):
        seen.append(str(self.parent))
        return real(self, *args, **kwargs)

    monkeypatch.setattr(detect.Path, "read_text", spy)
    detect.check_dmi_files(SPECS)
    assert set(seen) == {"/sys/class/dmi/id"}


def test_spec_without_dmi_match_never_matches(dmi):
    dmi(sys_vendor="anything")
    assert detect.check_dmi_files((ProviderSpec(name="x"),)) is None


def test_uses_registry_by_default(dmi, monkeypatch):
    monkeypatch.setattr(providers, "_registry", {s.name: s for s in SPECS})
    dmi(sys_vendor="Google")
    assert detect.check_dmi_files() == "google"
