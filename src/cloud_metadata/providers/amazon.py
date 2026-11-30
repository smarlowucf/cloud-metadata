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

"""Amazon EC2 instance metadata service (IMDSv2, with IMDSv1 fallback).

Detection values (base URLs, probe path, token flow) come from ``provider.py``
in cloud-registration-engine. Key mappings follow the EC2 User Guide:
https://docs.aws.amazon.com/AWSEC2/latest/UserGuide/instance-identity-documents.html

``private-ipv4`` uses ``local-ipv4``, not the identity document's
``privateIp``, because ``privateIp`` holds the IPv6 address on an IPv6-only
instance. ``local-ipv4`` answers 404 there, which is reported as unavailable.
``public-ipv6`` is ``ipv6`` (the first IPv6 address of the primary network
interface; AWS IPv6 addresses are globally unique). EC2 has no private IPv6
address, so ``private-ipv6`` is not mapped.
"""

from cloud_metadata.providers._spec import Auth, Document, Probe, ProviderSpec

SPEC = ProviderSpec(
    name="amazon",
    dmi_match=("amazon", "ec2"),
    probes=(Probe("/latest/meta-data/"),),
    base_urls=("http://169.254.169.254", "http://[fd00:ec2::254]"),
    auth=Auth(
        method="PUT",
        path="/latest/api/token",
        request_headers={"X-aws-ec2-metadata-token-ttl-seconds": "60"},
        apply_header="X-aws-ec2-metadata-token",
    ),
    documents={
        "identity": Document("/latest/dynamic/instance-identity/document", "json"),
        "local-ipv4": Document("/latest/meta-data/local-ipv4", "text"),
        "public-ipv4": Document("/latest/meta-data/public-ipv4", "text"),
        "ipv6": Document("/latest/meta-data/ipv6", "text"),
        "hostname": Document("/latest/meta-data/hostname", "text"),
    },
    keys={
        "instance-id": ("identity", "instanceId"),
        "instance-type": ("identity", "instanceType"),
        "region": ("identity", "region"),
        "zone": ("identity", "availabilityZone"),
        "private-ipv4": ("local-ipv4", None),
        "public-ipv4": ("public-ipv4", None),
        "public-ipv6": ("ipv6", None),
        "ipv6": ("ipv6", None),
        "hostname": ("hostname", None),
        "image-id": ("identity", "imageId"),
    },
)
