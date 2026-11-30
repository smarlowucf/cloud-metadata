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
        "public-ipv4": Document("/latest/meta-data/public-ipv4", "text"),
        "hostname": Document("/latest/meta-data/hostname", "text"),
    },
    keys={
        "instance-id": ("identity", "instanceId"),
        "instance-type": ("identity", "instanceType"),
        "region": ("identity", "region"),
        "zone": ("identity", "availabilityZone"),
        "private-ip": ("identity", "privateIp"),
        "public-ip": ("public-ipv4", None),
        "hostname": ("hostname", None),
        "image-id": ("identity", "imageId"),
    },
)
