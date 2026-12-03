// Copyright (c) 2026 SUSE LLC. All rights reserved.
//
// This file is part of cloud-metadata. cloud-metadata provides one command
// and one Python API that return the same standard instance metadata on every
// supported public cloud.
//
// This program is free software: you can redistribute it and/or modify
// it under the terms of the GNU General Public License as published by
// the Free Software Foundation, either version 3 of the License, or
// (at your option) any later version.
//
// This program is distributed in the hope that it will be useful,
// but WITHOUT ANY WARRANTY; without even the implied warranty of
// MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
// GNU General Public License for more details.
//
// You should have received a copy of the GNU General Public License
// along with this program.  If not, see <http://www.gnu.org/licenses/>.

package cli

import (
	"runtime/debug"
	"strings"
)

// Version is the release that this binary was built from. A release build sets
// it with -ldflags "-X github.com/smarlowucf/cloud-metadata/go/internal/cli.Version=1.2.3".
// Without that, the module version that "go install pkg@version" records is
// used, and "dev" is the answer for a build from a checkout.
var Version = "dev"

// buildVersion is the module version of the main module, or "" if the binary
// has none. A build from a checkout reports "(devel)" or nothing at all.
func buildVersion() string {
	info, ok := debug.ReadBuildInfo()
	if !ok || info.Main.Version == "(devel)" {
		return ""
	}
	return info.Main.Version
}

// version returns the version to print, without a leading "v".
func version() string {
	if Version != "dev" {
		return Version
	}
	if v := strings.TrimPrefix(buildVersion(), "v"); v != "" {
		return v
	}
	return Version
}

// versionText is the output of --version, in the form that argparse prints.
func versionText() string { return Prog + " " + version() + "\n" }
