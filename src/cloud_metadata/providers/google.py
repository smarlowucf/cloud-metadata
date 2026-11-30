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

"""Google Compute Engine metadata server.

Detection values (base URLs, probe path, header) come from ``provider.py`` in
cloud-registration-engine. The instance document is the recursive JSON view of
``/computeMetadata/v1/instance/``; see
https://cloud.google.com/compute/docs/metadata/predefined-metadata-keys

Machine type and zone are full resource paths, so the mappings use the
``basename`` and ``strip_zone_suffix`` helpers from ``functions.py``.

Google reports IPv6 addresses in ``ipv6s`` of the network interface, for both
internal (unique local, ``fd20::/20``) and external (global, ``2600:1900::/24``)
subnets, so the address is classified by range with the ``ipv6_private`` and
``ipv6_public`` helpers. The JSON shape of ``ipv6s`` is not confirmed on a real
instance. The helpers accept a string or a list, with or without a prefix
length.
"""

from cloud_metadata.providers._spec import Document, Probe, ProviderSpec

_NIC = "networkInterfaces[0]"

SPEC = ProviderSpec(
    name="google",
    dmi_match=("google",),
    probes=(Probe("/computeMetadata/v1/"),),
    base_urls=(
        "http://metadata.google.internal",
        "http://169.254.169.254",
        "http://[::ffff:169.254.169.254]",
    ),
    request_headers={"Metadata-Flavor": "Google"},
    documents={
        "instance": Document("/computeMetadata/v1/instance/?recursive=true", "json"),
    },
    keys={
        "instance-id": ("instance", "id"),
        "instance-type": ("instance", "basename(machineType)"),
        "region": ("instance", "strip_zone_suffix(basename(zone))"),
        "zone": ("instance", "basename(zone)"),
        "private-ipv4": ("instance", f"{_NIC}.ip"),
        "private-ipv6": ("instance", f"ipv6_private({_NIC}.ipv6s)"),
        "public-ipv4": ("instance", f"{_NIC}.accessConfigs[0].externalIp"),
        "public-ipv6": ("instance", f"ipv6_public({_NIC}.ipv6s)"),
        "ipv6": ("instance", f"first_ipv6({_NIC}.ipv6s)"),
        "hostname": ("instance", "hostname"),
        "image-id": ("instance", "image"),
    },
)
