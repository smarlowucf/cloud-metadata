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

package detect

import (
	"net/http"
	"os"
	"path/filepath"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/smarlowucf/cloud-metadata/go/internal/engine"
	"github.com/smarlowucf/cloud-metadata/go/internal/errs"
	"github.com/smarlowucf/cloud-metadata/go/internal/httpx"
	"github.com/smarlowucf/cloud-metadata/go/internal/nettest"
	"github.com/smarlowucf/cloud-metadata/go/internal/spec"
)

const timeout = time.Second

type logs struct {
	mu    sync.Mutex
	lines []string
}

func (l *logs) Warnf(format string, args ...any) {
	l.mu.Lock()
	defer l.mu.Unlock()
	l.lines = append(l.lines, strings.TrimSpace(sprintf(format, args...)))
}

func sprintf(format string, args ...any) string {
	var b strings.Builder
	engine.NewLogger(&b).Warnf(format, args...)
	return b.String()
}

func provider(name string, dmi ...string) *spec.Spec {
	return &spec.Spec{
		Name:     name,
		DMIMatch: dmi,
		Probes:   []spec.Probe{{Path: "/" + name}},
		BaseURLs: []string{"http://" + name + ".test"},
	}
}

type fixture struct {
	t       *testing.T
	net     *nettest.Network
	det     *Detector
	logs    *logs
	dmiDir  string
	environ map[string]string
}

// newFixture has three providers, alpha, beta and gamma, and an empty DMI
// directory. No provider answers until the test says so.
func newFixture(t *testing.T) *fixture {
	t.Helper()
	network := nettest.New(t)
	l := &logs{}
	reg, err := spec.NewRegistry(
		provider("alpha", "alpha-cloud"),
		provider("beta", "beta-cloud", "betacorp"),
		provider("gamma", "gamma"),
	)
	if err != nil {
		t.Fatal(err)
	}
	f := &fixture{t: t, net: network, logs: l, dmiDir: t.TempDir(), environ: map[string]string{}}
	f.environ[DMIDirEnv] = f.dmiDir
	f.det = &Detector{
		Engine:   engine.New(httpx.NewWithTransport(network.Transport()), l),
		Registry: reg,
		Log:      l,
		Getenv:   func(name string) (string, bool) { v, ok := f.environ[name]; return v, ok },
	}
	return f
}

func (f *fixture) dmi(name, content string) {
	f.t.Helper()
	if err := os.WriteFile(filepath.Join(f.dmiDir, name), []byte(content), 0o600); err != nil {
		f.t.Fatal(err)
	}
}

// answer makes a provider's probe path answer 200.
func (f *fixture) answer(name string) {
	f.net.HandleFunc(name+".test", func(w http.ResponseWriter, r *http.Request) {
		if r.URL.Path == "/"+name {
			_, _ = w.Write([]byte("ok"))
			return
		}
		http.NotFound(w, r)
	})
}

func TestMatchDMIText(t *testing.T) {
	specs := []*spec.Spec{provider("a", "amazon", "ec2"), provider("b", "microsoft"), provider("c", "ec2")}
	for text, want := range map[string]string{
		"Amazon EC2":                        "a",
		"  AMAZON \n":                       "a",
		"\x1c\x1dMicrosoft Corporation\x1f": "b",
		"i-ec2":                             "a", // the first provider wins
		"Google":                            "",
		"":                                  "",
	} {
		got, ok := MatchDMIText(text, specs)
		if got != want || ok != (want != "") {
			t.Errorf("MatchDMIText(%q) = %q, %v", text, got, ok)
		}
	}
	if _, ok := MatchDMIText("anything", nil); ok {
		t.Error("no providers match nothing")
	}
}

func TestCheckDMIFiles(t *testing.T) {
	f := newFixture(t)
	if name, ok := f.det.CheckDMIFiles(); ok {
		t.Errorf("an empty directory matched %q", name)
	}
	f.dmi("sys_vendor", "Unrelated Inc.\n")
	f.dmi("product_name", "Standard PC\n")
	if name, ok := f.det.CheckDMIFiles(); ok {
		t.Errorf("matched %q", name)
	}
	f.dmi("chassis_asset_tag", "BetaCorp-12345\n")
	if name, ok := f.det.CheckDMIFiles(); !ok || name != "beta" {
		t.Errorf("got %q, %v", name, ok)
	}
	// An earlier file wins over a later one.
	f.dmi("sys_vendor", "ALPHA-CLOUD\n")
	if name, _ := f.det.CheckDMIFiles(); name != "alpha" {
		t.Errorf("sys_vendor must be read first, got %q", name)
	}
}

func TestCheckDMIFilesSkipsUnreadableFiles(t *testing.T) {
	f := newFixture(t)
	f.dmi("sys_vendor", "\xff\xfe alpha-cloud") // not UTF-8
	if err := os.Mkdir(filepath.Join(f.dmiDir, "product_name"), 0o700); err != nil {
		t.Fatal(err)
	}
	f.dmi("chassis_asset_tag", "gamma")
	if name, ok := f.det.CheckDMIFiles(); !ok || name != "gamma" {
		t.Errorf("got %q, %v", name, ok)
	}
}

func TestDMIDirectoryDefaultsAndOverride(t *testing.T) {
	f := newFixture(t)
	delete(f.environ, DMIDirEnv)
	// With no override the system directory is used: whatever it holds, a
	// provider with an unmatchable name must not be found there.
	f.det.Registry, _ = spec.NewRegistry(provider("never", "no-such-vendor-xyzzy"))
	if _, ok := f.det.CheckDMIFiles(); ok {
		t.Error("the default directory matched a made-up vendor")
	}
	if DefaultDMIDir != "/sys/class/dmi/id" {
		t.Errorf("DefaultDMIDir = %q", DefaultDMIDir)
	}
	f.environ[DMIDirEnv] = f.dmiDir
	f.dmi("sys_vendor", "no-such-vendor-xyzzy")
	if name, ok := f.det.CheckDMIFiles(); !ok || name != "never" {
		t.Errorf("DMI_DIR_PATH was not used: %q, %v", name, ok)
	}
}

func TestGetenvDefaultsToTheProcessEnvironment(t *testing.T) {
	t.Setenv(DMIDirEnv, t.TempDir())
	t.Setenv(ProviderEnv, "alpha")
	f := newFixture(t)
	f.det.Getenv = nil
	name, err := f.det.Detect(timeout)
	if err != nil || name != "alpha" {
		t.Errorf("got %q, %v", name, err)
	}
	if _, ok := f.det.CheckDMIFiles(); ok {
		t.Error("an empty temporary directory must not match")
	}
}

func TestCheckIMDS(t *testing.T) {
	f := newFixture(t)
	alpha, _ := f.det.Registry.Get("alpha")
	if ok, err := f.det.CheckIMDS(alpha, timeout); ok || err != nil {
		t.Errorf("unreachable: %v, %v", ok, err)
	}
	f.answer("alpha")
	if ok, err := f.det.CheckIMDS(alpha, timeout); !ok || err != nil {
		t.Errorf("answering: %v, %v", ok, err)
	}
	beta, _ := f.det.Registry.Get("beta")
	f.net.HandleFunc("beta.test", func(w http.ResponseWriter, r *http.Request) { w.WriteHeader(500) })
	if ok, err := f.det.CheckIMDS(beta, timeout); ok || err != nil {
		t.Errorf("an HTTP error is no match: %v, %v", ok, err)
	}
}

func TestCheckIMDSTriesEveryProbeAndNeedsOne(t *testing.T) {
	f := newFixture(t)
	s := provider("multi")
	s.Probes = []spec.Probe{{Path: "/first"}, {Path: "/second"}}
	var seen []string
	f.net.HandleFunc("multi.test", func(w http.ResponseWriter, r *http.Request) {
		seen = append(seen, r.URL.Path)
		if r.URL.Path == "/second" {
			return
		}
		http.NotFound(w, r)
	})
	if ok, err := f.det.CheckIMDS(s, timeout); !ok || err != nil || strings.Join(seen, ",") != "/first,/second" {
		t.Errorf("got %v, %v, probes %v", ok, err, seen)
	}
	s.Probes = nil
	if ok, err := f.det.CheckIMDS(s, timeout); ok || err != nil {
		t.Errorf("a provider without probes never matches: %v, %v", ok, err)
	}
}

func TestCheckIMDSUsesTheTokenFlow(t *testing.T) {
	f := newFixture(t)
	s := provider("tok")
	s.Auth = &spec.Auth{Method: "PUT", Path: "/token", ApplyHeader: "X-Token"}
	f.net.HandleFunc("tok.test", func(w http.ResponseWriter, r *http.Request) {
		switch {
		case r.Method == "PUT":
			_, _ = w.Write([]byte("t0k"))
		case r.Header.Get("X-Token") == "t0k":
			_, _ = w.Write([]byte("ok"))
		default:
			w.WriteHeader(401)
		}
	})
	if ok, err := f.det.CheckIMDS(s, timeout); !ok || err != nil {
		t.Errorf("got %v, %v", ok, err)
	}
}

func TestCheckIMDSPropagatesOtherErrors(t *testing.T) {
	f := newFixture(t)
	s := provider("bad")
	s.BaseURLs = []string{"https://bad.test"}
	if _, err := f.det.CheckIMDS(s, timeout); !errs.Is(err, errs.Usage) {
		t.Errorf("got %v", err)
	}
}

func TestDetectOverride(t *testing.T) {
	f := newFixture(t)
	f.environ[ProviderEnv] = "beta"
	if name, err := f.det.Detect(timeout); err != nil || name != "beta" {
		t.Fatalf("got %q, %v", name, err)
	}
	// The override is looked up every time and never cached.
	f.environ[ProviderEnv] = "gamma"
	if name, _ := f.det.Detect(timeout); name != "gamma" {
		t.Errorf("got %q", name)
	}
	f.environ[ProviderEnv] = "nope"
	_, err := f.det.Detect(timeout)
	if !errs.Is(err, errs.ProviderNotDetected) || err.Error() != "unknown provider 'nope' (registered: alpha, beta, gamma)" {
		t.Errorf("got %v", err)
	}
	if f.net.Dials("alpha.test")+f.net.Dials("beta.test")+f.net.Dials("gamma.test") != 0 {
		t.Error("an override must not cause requests")
	}
}

// What the override gave must not be remembered once the variable is gone.
func TestOverrideResultDoesNotLeakIntoLaterDetection(t *testing.T) {
	f := newFixture(t)
	f.environ[ProviderEnv] = "beta"
	if name, err := f.det.Detect(timeout); err != nil || name != "beta" {
		t.Fatalf("got %q, %v", name, err)
	}
	delete(f.environ, ProviderEnv)
	if name, err := f.det.Detect(timeout); err == nil {
		t.Errorf("detected %q from the cache of an override", name)
	}
}

func TestEmptyOverrideIsIgnored(t *testing.T) {
	f := newFixture(t)
	f.environ[ProviderEnv] = ""
	f.dmi("sys_vendor", "gamma")
	f.answer("gamma")
	if name, err := f.det.Detect(timeout); err != nil || name != "gamma" {
		t.Errorf("got %q, %v", name, err)
	}
}

func TestDetectViaDMIConfirmedByTheService(t *testing.T) {
	f := newFixture(t)
	f.dmi("product_name", "Beta-Cloud VM")
	f.answer("beta")
	name, err := f.det.Detect(timeout)
	if err != nil || name != "beta" || len(f.logs.lines) != 0 {
		t.Errorf("got %q, %v, logs %q", name, err, f.logs.lines)
	}
	if f.net.Dials("alpha.test") != 0 {
		t.Error("only the DMI provider is probed")
	}
}

func TestDetectTrustsDMIWhenTheServiceDoesNotAnswer(t *testing.T) {
	f := newFixture(t)
	f.dmi("sys_vendor", "alpha-cloud")
	name, err := f.det.Detect(timeout)
	if err != nil || name != "alpha" {
		t.Fatalf("got %q, %v", name, err)
	}
	want := "DMI identifies alpha but its metadata service did not answer; trusting DMI"
	if len(f.logs.lines) != 1 || f.logs.lines[0] != want {
		t.Errorf("logs %q, want %q", f.logs.lines, want)
	}
}

func TestDetectProbesProvidersInRegistryOrder(t *testing.T) {
	f := newFixture(t)
	f.answer("beta")
	f.answer("gamma")
	name, err := f.det.Detect(timeout)
	if err != nil || name != "beta" {
		t.Errorf("got %q, %v; the first answering provider wins", name, err)
	}
	if f.net.Dials("alpha.test") != 1 || f.net.Dials("gamma.test") != 0 {
		t.Errorf("alpha dialled %d times and gamma %d", f.net.Dials("alpha.test"), f.net.Dials("gamma.test"))
	}
}

func TestDetectIsCached(t *testing.T) {
	f := newFixture(t)
	f.answer("gamma")
	for i := 0; i < 3; i++ {
		if name, err := f.det.Detect(timeout); err != nil || name != "gamma" {
			t.Fatalf("got %q, %v", name, err)
		}
	}
	if f.net.Dials("gamma.test") != 1 {
		t.Errorf("gamma dialled %d times, want 1", f.net.Dials("gamma.test"))
	}
}

func TestDetectFailureIsNotCached(t *testing.T) {
	f := newFixture(t)
	if _, err := f.det.Detect(timeout); err == nil {
		t.Fatal("nothing answers")
	}
	f.answer("alpha")
	if name, err := f.det.Detect(timeout); err != nil || name != "alpha" {
		t.Errorf("got %q, %v", name, err)
	}
}

func TestDetectNothingFound(t *testing.T) {
	f := newFixture(t)
	t.Setenv("PATH", t.TempDir()) // no dmidecode
	_, err := f.det.Detect(timeout)
	want := "could not detect a cloud provider (registered: alpha, beta, gamma); set CLOUD_METADATA_PROVIDER to override"
	if !errs.Is(err, errs.ProviderNotDetected) || err.Error() != want {
		t.Errorf("got %v", err)
	}
	empty := newFixture(t)
	empty.det.Registry, _ = spec.NewRegistry()
	t.Setenv("PATH", t.TempDir())
	if _, err := empty.det.Detect(timeout); err == nil || !strings.Contains(err.Error(), "(registered: none)") {
		t.Errorf("got %v", err)
	}
}

func TestDetectPropagatesUsageErrors(t *testing.T) {
	f := newFixture(t)
	bad := provider("bad")
	bad.BaseURLs = []string{"https://bad.test"}
	f.det.Registry, _ = spec.NewRegistry(bad)
	if _, err := f.det.Detect(timeout); !errs.Is(err, errs.Usage) {
		t.Errorf("via probes: got %v", err)
	}
	f.dmi("sys_vendor", "bad")
	f.det.Registry, _ = spec.NewRegistry(bad)
	bad.DMIMatch = []string{"bad"}
	if _, err := f.det.Detect(timeout); !errs.Is(err, errs.Usage) {
		t.Errorf("via DMI: got %v", err)
	}
}

// fakeDmidecode puts a script called dmidecode first on PATH.
func fakeDmidecode(t *testing.T, script string) {
	t.Helper()
	dir := t.TempDir()
	if err := os.WriteFile(filepath.Join(dir, "dmidecode"), []byte("#!/bin/sh\n"+script+"\n"), 0o700); err != nil {
		t.Fatal(err)
	}
	t.Setenv("PATH", dir+string(os.PathListSeparator)+os.Getenv("PATH"))
}

func TestCheckDmidecode(t *testing.T) {
	f := newFixture(t)
	fakeDmidecode(t, `[ "$1 $2" = "-s system-manufacturer" ] && echo "BetaCorp, Inc."`)
	if name, ok := f.det.CheckDmidecode(); !ok || name != "beta" {
		t.Errorf("got %q, %v", name, ok)
	}
}

func TestCheckDmidecodeFindsNothingWhenItFails(t *testing.T) {
	for name, script := range map[string]string{
		"exit status": `echo "BetaCorp"; exit 1`,
		"no match":    `echo "Somebody Else"`,
		"no output":   `exit 0`,
		"bad bytes":   `printf '\377\376 nothing'`,
	} {
		t.Run(name, func(t *testing.T) {
			f := newFixture(t)
			fakeDmidecode(t, script)
			if found, ok := f.det.CheckDmidecode(); ok {
				t.Errorf("found %q", found)
			}
		})
	}
}

func TestCheckDmidecodeNotInstalled(t *testing.T) {
	f := newFixture(t)
	t.Setenv("PATH", t.TempDir())
	if _, ok := f.det.CheckDmidecode(); ok {
		t.Error("a missing dmidecode finds nothing")
	}
}

func TestCheckDmidecodeTimesOut(t *testing.T) {
	f := newFixture(t)
	f.det.DmidecodeTimeout = 200 * time.Millisecond
	fakeDmidecode(t, `sleep 30; echo betacorp`)
	start := time.Now()
	if _, ok := f.det.CheckDmidecode(); ok {
		t.Error("a hanging dmidecode must find nothing")
	}
	if time.Since(start) > 10*time.Second {
		t.Errorf("took %v", time.Since(start))
	}
}

func TestDetectFallsBackToDmidecodeLast(t *testing.T) {
	f := newFixture(t)
	fakeDmidecode(t, `echo gamma`)
	name, err := f.det.Detect(timeout)
	if err != nil || name != "gamma" {
		t.Errorf("got %q, %v", name, err)
	}
	// The probes ran first, and found nothing.
	if f.net.Dials("alpha.test") == 0 {
		t.Error("the providers must be probed before dmidecode is tried")
	}
}

func TestDmidecodeIsNotUsedWhenAProbeAnswers(t *testing.T) {
	f := newFixture(t)
	marker := filepath.Join(t.TempDir(), "ran")
	fakeDmidecode(t, `touch `+marker+`; echo gamma`)
	f.answer("alpha")
	if name, err := f.det.Detect(timeout); err != nil || name != "alpha" {
		t.Fatalf("got %q, %v", name, err)
	}
	if _, err := os.Stat(marker); err == nil {
		t.Error("dmidecode ran although a probe answered")
	}
}
