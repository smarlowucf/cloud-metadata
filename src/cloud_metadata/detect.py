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

"""Detect which cloud provider the process is running on.

The DMI and ``dmidecode`` checks are ported from ``provider.py`` in
cloud-registration-engine (https://github.com/SUSE-Enceladus/cloud-registration-engine,
commit 84815e24604012832bcafee155cc1a560ebf11e0), which is
Copyright (c) 2026 SUSE LLC and licensed GPL-3.0-or-later.
"""

import logging
import os
from collections.abc import Iterable
from pathlib import Path

from cloud_metadata import _http, engine, providers
from cloud_metadata.errors import MetadataUnavailable
from cloud_metadata.providers._spec import ProviderSpec

logger = logging.getLogger(__name__)

DEFAULT_DMI_DIR = "/sys/class/dmi/id"
DMI_FILES = ("sys_vendor", "product_name", "chassis_asset_tag")


def match_dmi_text(text: str, specs: Iterable[ProviderSpec]) -> str | None:
    """Return the first provider whose ``dmi_match`` occurs in ``text``.

    The comparison is case-insensitive. Providers are tried in the order given.
    """
    lowered = text.strip().lower()
    for spec in specs:
        if any(fragment in lowered for fragment in spec.dmi_match):
            return spec.name
    return None


def check_dmi_files(specs: Iterable[ProviderSpec] | None = None) -> str | None:
    """Look for a provider in the DMI files.

    The directory is ``/sys/class/dmi/id`` unless ``DMI_DIR_PATH`` is set.
    Files that are missing or unreadable are skipped.

    Returns:
        The provider name, or ``None`` if nothing matches.
    """
    candidates = tuple(providers.specs() if specs is None else specs)
    base_dir = Path(os.environ.get("DMI_DIR_PATH", DEFAULT_DMI_DIR))
    for file_name in DMI_FILES:
        try:
            content = (base_dir / file_name).read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        name = match_dmi_text(content, candidates)
        if name is not None:
            return name
    return None


def check_imds(spec: ProviderSpec, *, timeout: float = _http.DEFAULT_TIMEOUT) -> bool:
    """Return True if the provider's metadata service answers a probe.

    Each probe path is requested through :func:`cloud_metadata.engine.request`,
    so it uses the provider's headers, token flow and every base URL. Any
    successful response counts. A provider without probes never matches.
    """
    for probe in spec.probes:
        try:
            engine.request(spec, probe.path, timeout=timeout)
        except MetadataUnavailable as err:
            logger.debug("%s: probe %s failed: %s", spec.name, probe.path, err)
            continue
        return True
    return False
