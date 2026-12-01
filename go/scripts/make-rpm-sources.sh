#!/bin/sh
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

# Write the two source files that cloud-metadata.spec needs:
#
#   cloud-metadata-VERSION.tar.gz   the committed tree (git archive of HEAD)
#   vendor.tar.xz                   the Go modules that the build needs, so that
#                                   the RPM build does not need the network
#
# Usage: go/scripts/make-rpm-sources.sh [OUTPUT_DIR]   (default: the current directory)
#
# Uncommitted changes are not in the archive. The output does not depend on
# the time or the user, so running it twice on the same commit and with the
# same Go gives the same files.
set -eu

root=$(cd "$(dirname "$0")/../.." && pwd)
out=$(mkdir -p "${1:-.}" && cd "${1:-.}" && pwd)
version=$(sed -n 's/^version = "\(.*\)"$/\1/p' "$root/pyproject.toml" | head -n 1)
[ -n "$version" ] || { echo "no version in pyproject.toml" >&2; exit 1; }

work=$(mktemp -d)
trap 'rm -rf "$work"' EXIT

# One tar command for both archives: sorted names, a fixed time and no owner.
# The pax format would add the access and change time of every file.
tar_reproducible() {
    tar --format=gnu --sort=name --mtime='@0' --owner=0 --group=0 --numeric-owner "$@"
}

# The source archive. git archive writes the commit time into its entries, so
# repack it with the fixed time. The tarball is not compressed with a name or
# a time in its header (gzip -n).
git -C "$root" archive --prefix="cloud-metadata-$version/" HEAD | tar -x -C "$work"
tar_reproducible -C "$work" -c "cloud-metadata-$version" | gzip -n -9 \
    > "$out/cloud-metadata-$version.tar.gz"

# The vendor archive, made from the go.mod and go.sum of that same tree.
(
    cd "$work/cloud-metadata-$version/go"
    GOFLAGS= GOTOOLCHAIN=local go mod vendor -o "$work/vendor"
)
tar_reproducible -C "$work" -c vendor | xz -9 > "$out/vendor.tar.xz"

echo "wrote $out/cloud-metadata-$version.tar.gz"
echo "wrote $out/vendor.tar.xz"
