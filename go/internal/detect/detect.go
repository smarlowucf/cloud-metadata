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

// Package detect finds out which cloud provider the process runs on.
//
// The DMI and dmidecode checks are ported from provider.py in
// cloud-registration-engine
// (https://github.com/SUSE-Enceladus/cloud-registration-engine, commit
// 84815e24604012832bcafee155cc1a560ebf11e0), which is Copyright (c) 2026 SUSE
// LLC and licensed GPL-3.0-or-later. It follows src/cloud_metadata/detect.py.
package detect

import (
	"context"
	"os"
	"os/exec"
	"path/filepath"
	"strings"
	"time"
	"unicode/utf8"

	"github.com/smarlowucf/cloud-metadata/go/internal/engine"
	"github.com/smarlowucf/cloud-metadata/go/internal/errs"
	"github.com/smarlowucf/cloud-metadata/go/internal/pycompat"
	"github.com/smarlowucf/cloud-metadata/go/internal/spec"
)

// Defaults and environment variable names.
const (
	DefaultDMIDir    = "/sys/class/dmi/id"
	ProviderEnv      = "CLOUD_METADATA_PROVIDER"
	DMIDirEnv        = "DMI_DIR_PATH"
	DefaultDmidecode = 5 * time.Second
)

// DMIFiles are the files under the DMI directory that name the platform.
var DMIFiles = []string{"sys_vendor", "product_name", "chassis_asset_tag"}

// Detector detects the provider. It keeps the result for the life of the
// process, except for the environment override.
type Detector struct {
	Engine   *engine.Engine
	Registry *spec.Registry
	Log      engine.Logger
	// Getenv looks up an environment variable. It defaults to os.LookupEnv.
	Getenv func(string) (string, bool)
	// DmidecodeTimeout is how long dmidecode may run. It defaults to 5 seconds.
	DmidecodeTimeout time.Duration

	detected string
}

func (d *Detector) getenv(name string) (string, bool) {
	if d.Getenv != nil {
		return d.Getenv(name)
	}
	return os.LookupEnv(name)
}

// MatchDMIText returns the first provider whose dmi_match occurs in text. The
// comparison is case-insensitive, and providers are tried in the order given.
func MatchDMIText(text string, specs []*spec.Spec) (string, bool) {
	lowered := strings.ToLower(pycompat.Strip(text))
	for _, s := range specs {
		for _, fragment := range s.DMIMatch {
			if strings.Contains(lowered, fragment) {
				return s.Name, true
			}
		}
	}
	return "", false
}

// CheckDMIFiles looks for a provider in the DMI files. The directory is
// /sys/class/dmi/id unless DMI_DIR_PATH is set. Files that are missing or
// unreadable are skipped.
func (d *Detector) CheckDMIFiles() (string, bool) {
	dir, ok := d.getenv(DMIDirEnv)
	if !ok {
		dir = DefaultDMIDir
	}
	for _, name := range DMIFiles {
		content, err := os.ReadFile(filepath.Join(dir, name))
		if err != nil || !utf8.Valid(content) {
			continue
		}
		if found, ok := MatchDMIText(string(content), d.Registry.Specs()); ok {
			return found, true
		}
	}
	return "", false
}

// CheckIMDS reports whether the provider's metadata service answers a probe.
// Each probe path is requested through the engine, so it uses the provider's
// headers, token flow and every base URL. Any successful response counts. A
// provider without probes never matches.
func (d *Detector) CheckIMDS(s *spec.Spec, timeout time.Duration) (bool, error) {
	for _, probe := range s.Probes {
		_, err := d.Engine.Request(s, "GET", probe.Path, timeout)
		if err == nil {
			return true, nil
		}
		if !errs.Is(err, errs.MetadataUnavailable) {
			return false, err
		}
	}
	return false, nil
}

// CheckDmidecode looks for a provider in the output of dmidecode. It finds
// nothing if dmidecode is not on PATH, fails or times out. Container images
// usually have no dmidecode, and then this check does nothing.
func (d *Detector) CheckDmidecode() (string, bool) {
	path, err := exec.LookPath("dmidecode")
	if err != nil {
		return "", false
	}
	limit := d.DmidecodeTimeout
	if limit == 0 {
		limit = DefaultDmidecode
	}
	ctx, cancel := context.WithTimeout(context.Background(), limit)
	defer cancel()
	cmd := exec.CommandContext(ctx, path, "-s", "system-manufacturer")
	cmd.WaitDelay = time.Second // a child that keeps the pipe open must not hang us
	output, err := cmd.Output()
	if err != nil {
		return "", false
	}
	return MatchDMIText(strings.ToValidUTF8(string(output), "\ufffd"), d.Registry.Specs())
}

// Detect returns the name of the provider this process is running on.
//
// Order:
//
//  1. CLOUD_METADATA_PROVIDER, which must name a registered provider.
//  2. DMI files. A match is confirmed with that provider's metadata probes. If
//     the probes fail, DMI is trusted and a warning is logged.
//  3. If DMI is inconclusive, every provider's probes in registry order.
//  4. dmidecode.
//
// The result is cached. The override is not.
func (d *Detector) Detect(timeout time.Duration) (string, error) {
	if override, _ := d.getenv(ProviderEnv); override != "" {
		s, err := d.Registry.Get(override)
		if err != nil {
			return "", err
		}
		return s.Name, nil
	}
	if d.detected != "" {
		return d.detected, nil
	}
	name, err := d.detect(timeout)
	if err != nil {
		return "", err
	}
	d.detected = name
	return name, nil
}

func (d *Detector) detect(timeout time.Duration) (string, error) {
	if name, ok := d.CheckDMIFiles(); ok {
		s, err := d.Registry.Get(name)
		if err != nil {
			return "", err
		}
		answered, err := d.CheckIMDS(s, timeout)
		if err != nil {
			return "", err
		}
		if !answered {
			d.Log.Warnf("DMI identifies %s but its metadata service did not answer; trusting DMI", name)
		}
		return name, nil
	}
	for _, s := range d.Registry.Specs() {
		answered, err := d.CheckIMDS(s, timeout)
		if err != nil {
			return "", err
		}
		if answered {
			return s.Name, nil
		}
	}
	if name, ok := d.CheckDmidecode(); ok {
		return name, nil
	}
	known := strings.Join(d.Registry.Names(), ", ")
	if known == "" {
		known = "none"
	}
	return "", errs.New(errs.ProviderNotDetected,
		"could not detect a cloud provider (registered: %s); set %s to override", known, ProviderEnv)
}
