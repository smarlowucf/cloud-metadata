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

"""Alibaba Cloud ECS instance metadata service (token mode with fallback).

The service answers one plain-text value per path under ``/latest/meta-data/``,
so every key has its own text document. Paths, the token flow and the address
follow
https://www.alibabacloud.com/help/en/ecs/user-guide/view-instance-metadata

``public-ipv4`` is the public address of the primary network interface.
``eipv4`` (an attached Elastic IP) is not mapped.

IPv6 addresses are at ``network/interfaces/macs/<mac>/ipv6s``, so the ``mac``
document is fetched first and put into the path. Nothing in the metadata says
whether an address is public or private, so only the scope-less ``ipv6`` key is
mapped and ``private-ipv6`` and ``public-ipv6`` stay unavailable. The format of
``ipv6s`` is not confirmed on a real instance (the documentation shows an
unquoted ``[2408:...]``), so ``first_ipv6`` reads it as text.
"""

from cloud_metadata.providers._spec import Auth, Document, Probe, ProviderSpec

_META = "/latest/meta-data"

SPEC = ProviderSpec(
    name="alibaba",
    dmi_match=("alibaba",),
    probes=(Probe(f"{_META}/"),),
    base_urls=("http://100.100.100.200",),
    auth=Auth(
        method="PUT",
        path="/latest/api/token",
        request_headers={"X-aliyun-ecs-metadata-token-ttl-seconds": "21600"},
        apply_header="X-aliyun-ecs-metadata-token",
    ),
    documents={
        "instance-id": Document(f"{_META}/instance-id", "text"),
        "instance-type": Document(f"{_META}/instance/instance-type", "text"),
        "region-id": Document(f"{_META}/region-id", "text"),
        "zone-id": Document(f"{_META}/zone-id", "text"),
        "private-ipv4": Document(f"{_META}/private-ipv4", "text"),
        "public-ipv4": Document(f"{_META}/public-ipv4", "text"),
        "hostname": Document(f"{_META}/hostname", "text"),
        "mac": Document(f"{_META}/mac", "text"),
        "ipv6s": Document(
            f"{_META}/network/interfaces/macs/{{mac}}/ipv6s",
            "text",
            params={"mac": "mac"},
        ),
        "image-id": Document(f"{_META}/image-id", "text"),
    },
    keys={
        "instance-id": ("instance-id", None),
        "instance-type": ("instance-type", None),
        "region": ("region-id", None),
        "zone": ("zone-id", None),
        "private-ipv4": ("private-ipv4", None),
        "public-ipv4": ("public-ipv4", None),
        "hostname": ("hostname", None),
        "ipv6": ("ipv6s", "first_ipv6(@)"),
        "image-id": ("image-id", None),
    },
)
