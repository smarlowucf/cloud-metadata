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

"""Oracle Cloud Infrastructure instance metadata service (IMDS v2).

Endpoints, header and field names follow
https://docs.oracle.com/en-us/iaas/Content/Compute/Tasks/gettingmetadata.htm
The instance and its VNICs are separate documents. IPv4 and dual stack VNICs use
``169.254.169.254``; IPv6-only VNICs use ``[fd00:c1::a9fe:a9fe]``.

OCI does not expose a public IP address through IMDS, so ``public-ipv4`` and
``public-ipv6`` are not mapped and raise ``KeyNotAvailable``. The VNIC's
``ipv6Addresses`` are documented as private IPv6 addresses, so they map to
``private-ipv6``. No external service is called to work around the missing
public addresses.
"""

from cloud_metadata.providers._spec import Document, Probe, ProviderSpec

SPEC = ProviderSpec(
    name="oracle",
    dmi_match=("oraclecloud",),
    probes=(Probe("/opc/v2/instance/"),),
    base_urls=("http://169.254.169.254", "http://[fd00:c1::a9fe:a9fe]"),
    request_headers={"Authorization": "Bearer Oracle"},
    documents={
        "instance": Document("/opc/v2/instance/", "json"),
        "vnics": Document("/opc/v2/vnics/", "json"),
    },
    keys={
        "instance-id": ("instance", "id"),
        "instance-type": ("instance", "shape"),
        "region": ("instance", "canonicalRegionName"),
        "zone": ("instance", "availabilityDomain"),
        "private-ipv4": ("vnics", "[0].privateIp"),
        "private-ipv6": ("vnics", "[0].ipv6Addresses[0]"),
        "ipv6": ("vnics", "[0].ipv6Addresses[0]"),
        "hostname": ("instance", "hostname"),
        "image-id": ("instance", "image"),
    },
)
