#
# spec file for package cloud-metadata
#
# Copyright (c) 2026 SUSE LLC
#
# All modifications and additions to the file contributed by third parties
# remain the property of their copyright owners, unless otherwise agreed
# upon. The license for this file, and modifications and additions to the
# file, is the same license as for the pristine package itself (unless the
# license for the pristine package is not an Open Source License, in which
# case the license is the MIT License). An "Open Source License" is a
# license that conforms to the Open Source Definition (Version 1.9)
# published by the Open Source Initiative.

# Please submit bugfixes or comments via https://bugs.opensuse.org/
#


# The Go version of the cloud-metadata command, in go/ of the source tree. The
# Python version is built by python-cloud-metadata.spec. Both install
# /usr/bin/cloud-metadata, so the packages conflict.
#
# Source0 is a git archive of the tree and Source1 holds the Go modules, so the
# build needs no network. Make both with go/scripts/make-rpm-sources.sh.
Name:           cloud-metadata
Version:        1.4.0
Release:        0
Summary:        One metadata command for every public cloud
License:        GPL-3.0-or-later AND Apache-2.0 AND BSD-3-Clause
URL:            https://github.com/smarlowucf/cloud-metadata
Source0:        cloud-metadata-%{version}.tar.gz
Source1:        vendor.tar.xz
BuildRequires:  golang(API) >= 1.22
# The Python package ships the same command.
Conflicts:      cloud-metadata-python

%description
cloud-metadata prints the same standard instance metadata (instance ID,
region, IP address and so on) with the same command on every supported public
cloud: AWS, Azure, Google Cloud, Oracle Cloud Infrastructure and Alibaba
Cloud. The cloud is detected automatically.

This is the Go version. It is one binary with no dependency on Python, for
minimal systems and container images. It has the commands get, provider, keys,
query, raw, fetch, identity and versions, and no Python API.

%prep
%autosetup -n cloud-metadata-%{version}
# The Go modules of go/go.mod, as vendor/ next to it.
tar -xf %{SOURCE1} -C go

%build
cd go
# Only the Go from the build host, and only the vendored modules.
export GOTOOLCHAIN=local GOFLAGS=-mod=vendor GOCACHE=$PWD/.gocache CGO_ENABLED=0
go build -buildmode=pie -trimpath -buildvcs=false \
    -ldflags "-X github.com/smarlowucf/cloud-metadata/go/internal/cli.Version=%{version}" \
    -o cloud-metadata ./cmd/cloud-metadata

%install
install -D -m 0755 go/cloud-metadata %{buildroot}%{_bindir}/cloud-metadata

%check
cd go
# The tests use no network.
export GOTOOLCHAIN=local GOFLAGS=-mod=vendor GOCACHE=$PWD/.gocache CGO_ENABLED=0
go test ./...

%files
%license LICENSE
%license go/vendor/github.com/jmespath-community/go-jmespath/LICENSE
%license go/vendor/github.com/jmespath-community/go-jmespath/NOTICE
%license go/vendor/golang.org/x/exp/LICENSE
%doc README.md
%{_bindir}/cloud-metadata

