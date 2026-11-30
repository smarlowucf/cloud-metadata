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

"""Microsoft Azure Instance Metadata Service.

Detection values (base URLs, probe path, header) come from ``provider.py`` in
cloud-registration-engine. Key mappings follow
https://learn.microsoft.com/en-us/azure/virtual-machines/instance-metadata-service

The ``image-id`` key maps to ``storageProfile.imageReference.id``, which is
only set for images that are addressed by resource ID (for example a custom
or gallery image). Marketplace images report an empty ID, so ``image-id`` is
unavailable for them.
"""

from cloud_metadata.providers._spec import Document, Probe, ProviderSpec

_INSTANCE = "/metadata/instance?api-version=2021-02-01"
_NIC = "network.interface[0].ipv4.ipAddress[0]"
_NIC6 = "network.interface[0].ipv6.ipAddress[0]"

SPEC = ProviderSpec(
    name="microsoft",
    dmi_match=("microsoft", "azure"),
    probes=(Probe(_INSTANCE),),
    base_urls=("http://169.254.169.254", "http://[::ffff:169.254.169.254]"),
    request_headers={"Metadata": "true"},
    documents={"instance": Document(_INSTANCE, "json")},
    keys={
        "instance-id": ("instance", "compute.vmId"),
        "instance-type": ("instance", "compute.vmSize"),
        "region": ("instance", "compute.location"),
        "zone": ("instance", "compute.zone"),
        "private-ipv4": ("instance", f"{_NIC}.privateIpAddress"),
        "private-ipv6": ("instance", f"{_NIC6}.privateIpAddress"),
        "public-ipv4": ("instance", f"{_NIC}.publicIpAddress"),
        "public-ipv6": ("instance", f"{_NIC6}.publicIpAddress"),
        "ipv6": (
            "instance",
            f"first_ipv6([{_NIC6}.privateIpAddress, {_NIC6}.publicIpAddress])",
        ),
        "hostname": ("instance", "compute.osProfile.computerName"),
        "image-id": ("instance", "compute.storageProfile.imageReference.id"),
    },
)
