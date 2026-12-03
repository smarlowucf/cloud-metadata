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
	"strings"
	"testing"
)

func setVersion(t *testing.T, v string) {
	t.Helper()
	old := Version
	Version = v
	t.Cleanup(func() { Version = old })
}

func TestVersionOption(t *testing.T) {
	setVersion(t, "1.2.3")
	// Nothing is requested, so the empty scenario fails on any request.
	for _, args := range [][]string{
		{"--version"}, {"--vers"}, {"--v"}, {"--version", "get", "x"}, {"--bogus", "--version"},
	} {
		stdout, stderr, rc := runScenario(t, nil, args...)
		if stdout != "cloud-metadata 1.2.3\n" || stderr != "" || rc != ExitOK {
			t.Errorf("%v: rc=%d stdout=%q stderr=%q", args, rc, stdout, stderr)
		}
	}
}

func TestVersionIsOnlyATopLevelOption(t *testing.T) {
	setVersion(t, "1.2.3")
	stdout, stderr, rc := runScenario(t, nil, "keys", "--provider", "google", "--version")
	if rc != ExitUsage || stdout != "" || !strings.Contains(stderr, "unrecognized arguments: --version") {
		t.Errorf("rc=%d stdout=%q stderr=%q", rc, stdout, stderr)
	}
}

func TestHelpListsVersion(t *testing.T) {
	stdout, _, rc := runScenario(t, nil, "--help")
	if rc != ExitOK || !strings.Contains(stdout, "[--version]") ||
		!strings.Contains(stdout, "show program's version number and exit") {
		t.Errorf("rc=%d stdout=%q", rc, stdout)
	}
}

func TestVersionFallsBackToDev(t *testing.T) {
	// A test binary has no module version, and no release sets Version.
	setVersion(t, "dev")
	if got := version(); got != "dev" {
		t.Errorf("version() = %q, want dev", got)
	}
}
