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

from cloud_metadata.errors import (
    CloudMetadataError,
    KeyNotAvailable,
    MetadataUnavailable,
    ProviderNotDetected,
)


@pytest.mark.parametrize(
    "exc", [ProviderNotDetected, KeyNotAvailable, MetadataUnavailable]
)
def test_subclasses_base_error(exc):
    assert issubclass(exc, CloudMetadataError)
    assert issubclass(CloudMetadataError, Exception)


@pytest.mark.parametrize(
    "exc", [ProviderNotDetected, KeyNotAvailable, MetadataUnavailable]
)
def test_message_is_kept(exc):
    assert str(exc("boom")) == "boom"


def test_base_error_catches_subclasses():
    with pytest.raises(CloudMetadataError):
        raise KeyNotAvailable("no value")


def test_metadata_unavailable_status_defaults_to_none():
    assert MetadataUnavailable("down").status is None


def test_metadata_unavailable_keeps_status():
    error = MetadataUnavailable("denied", status=403)
    assert error.status == 403
    assert str(error) == "denied"
