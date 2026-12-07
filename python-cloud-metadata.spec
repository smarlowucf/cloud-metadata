#
# spec file for package python-cloud-metadata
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


# The package needs Python 3.11 or later (pyproject.toml).
# Take the flavours that the SLE 15 Python module set offers, then drop the
# older ones. These skip macros are per-package, as the python-rpm-macros
# documentation requires.
%{?sle15_python_module_pythons}
%define skip_python2 1
%define skip_python38 1
%define skip_python39 1
%define skip_python310 1
%if 0%{?suse_version} == 1500
# The unversioned python3 flavour is Python 3.6 on SLE 15.
%define skip_python3 1
%endif
Name:           python-cloud-metadata
Version:        1.4.0
Release:        0
Summary:        One metadata command and Python API for every public cloud
License:        GPL-3.0-or-later
URL:            https://github.com/smarlowucf/cloud-metadata
Source:         cloud_metadata-%{version}.tar.gz
BuildRequires:  %{python_module jmespath}
BuildRequires:  %{python_module pip}
BuildRequires:  %{python_module poetry-core >= 1.8.1}
BuildRequires:  %{python_module pytest}
BuildRequires:  fdupes
BuildRequires:  python-rpm-macros
Requires:       python-jmespath
# cloud-metadata is the Go version of the command, which also provides
# /usr/bin/cloud-metadata. It conflicts with cloud-metadata-python, so a
# system has one or the other. The Python flavours do not conflict with each
# other: they all provide cloud-metadata-python and none of them conflicts
# with it.
Conflicts:      cloud-metadata
Provides:       cloud-metadata-python
# The gcemetadata command replaces the older python-gcemetadata package. The
# name is written with %{nil} so that %python_subpackages does not turn it into
# the name of a flavour: the old package has no flavours.
Provides:       gcemetadata
Obsoletes:      python%{nil}-gcemetadata
Requires(post): update-alternatives
Requires(postun):update-alternatives
BuildArch:      noarch
%python_subpackages

%description
cloud-metadata provides one command and one Python API that return the same
standard instance metadata (instance ID, region, IP address and so on) on
every supported public cloud: AWS, Azure, Google Cloud, Oracle Cloud
Infrastructure and Alibaba Cloud. The cloud is detected automatically.

Each cloud is described by a small table that maps the standard keys to
JMESPath expressions. Further clouds can be registered at runtime.

The package also has the gcemetadata command, which takes the options of the
older gcemetadata tool and prints the same output, and replaces its package.

%prep
%autosetup -p1 -n cloud_metadata-%{version}

%build
%pyproject_wheel

%install
%pyproject_install
%python_clone -a %{buildroot}%{_bindir}/cloud-metadata
%python_clone -a %{buildroot}%{_bindir}/gcemetadata
# The same man page in every flavour: rpm lets packages share a file whose
# contents are the same.
install -d -m 755 %{buildroot}%{_mandir}/man1
install -m 644 man/gcemetadata.1 %{buildroot}%{_mandir}/man1/gcemetadata.1
%python_expand %fdupes %{buildroot}%{$python_sitelib}

%post
%python_install_alternative cloud-metadata gcemetadata

%postun
%python_uninstall_alternative cloud-metadata gcemetadata

%check
# The test suite uses no network access.
%pytest

%files %{python_files}
%license LICENSE
%doc README.md
%python_alternative %{_bindir}/cloud-metadata
%python_alternative %{_bindir}/gcemetadata
%{_mandir}/man1/gcemetadata.1%{?ext_man}
%{python_sitelib}/cloud_metadata
%{python_sitelib}/cloud_metadata-%{version}.dist-info

