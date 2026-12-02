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
	"bytes"
	"encoding/json"
	"fmt"
	"os"
	"path/filepath"
	"regexp"
	"strings"
	"testing"

	"github.com/smarlowucf/cloud-metadata/go/internal/httpx"
	"github.com/smarlowucf/cloud-metadata/go/internal/nettest"
	"github.com/smarlowucf/cloud-metadata/go/internal/spec"
)

type rule struct {
	Pattern string `json:"pattern"`
	Replace string `json:"replace"`
}

type corpusCase struct {
	Args     []string          `json:"args"`
	Scenario string            `json:"scenario"`
	Env      map[string]string `json:"env"`
	Columns  int               `json:"columns"`
	DMI      map[string]string `json:"dmi"`
	RC       int               `json:"rc"`
	Stdout   string            `json:"stdout"`
	Stderr   string            `json:"stderr"`
}

type corpus struct {
	Python    string                     `json:"python"`
	Normalize []rule                     `json:"normalize"`
	Scenarios map[string][]nettest.Route `json:"scenarios"`
	Cases     []corpusCase               `json:"cases"`
}

// The expected output comes from the Python tool: go/scripts/gen_cli_corpus.py.
func loadCorpus(t *testing.T) corpus {
	t.Helper()
	raw, err := os.ReadFile("testdata/corpus.json")
	if err != nil {
		t.Fatal(err)
	}
	var c corpus
	if err := json.Unmarshal(raw, &c); err != nil {
		t.Fatal(err)
	}
	return c
}

// normalize cuts off the parts of the standard error that differ by HTTP and
// JSON library, with the rules that the generator used for the Python side.
func (c corpus) normalize(t *testing.T, text string) string {
	t.Helper()
	for _, r := range c.Normalize {
		text = regexp.MustCompile("(?m)"+r.Pattern).ReplaceAllLiteralString(text, r.Replace)
	}
	return text
}

func builtins(t *testing.T) *spec.Registry {
	t.Helper()
	registry, err := spec.Builtins()
	if err != nil {
		t.Fatal(err)
	}
	return registry
}

func runCase(t *testing.T, c corpus, tc corpusCase) (stdout, stderr string, rc int) {
	t.Helper()
	t.Setenv("COLUMNS", fmt.Sprint(tc.Columns))
	t.Setenv("PATH", t.TempDir()) // no dmidecode
	environ := map[string]string{"DMI_DIR_PATH": "/nonexistent-dmi-dir"}
	if tc.DMI != nil {
		dir := t.TempDir()
		for name, content := range tc.DMI {
			if err := os.WriteFile(filepath.Join(dir, name), []byte(content), 0o600); err != nil {
				t.Fatal(err)
			}
		}
		environ["DMI_DIR_PATH"] = dir
	}
	for name, value := range tc.Env {
		environ[name] = value
	}
	var out, errOut bytes.Buffer
	app := &App{
		Registry: builtins(t),
		Client:   httpx.NewWithTransport(nettest.NewScenario(c.Scenarios[tc.Scenario])),
		Stdout:   &out,
		Stderr:   &errOut,
		Getenv:   func(name string) (string, bool) { v, ok := environ[name]; return v, ok },
	}
	rc = app.Run(tc.Args)
	return out.String(), errOut.String(), rc
}

func TestMatchesPythonCLI(t *testing.T) {
	c := loadCorpus(t)
	if len(c.Cases) < 300 {
		t.Fatalf("only %d cases: is the corpus complete?", len(c.Cases))
	}
	failures := 0
	for _, tc := range c.Cases {
		stdout, stderr, rc := runCase(t, c, tc)
		stderr = c.normalize(t, stderr)
		if stdout == tc.Stdout && stderr == tc.Stderr && rc == tc.RC {
			continue
		}
		if failures++; failures <= 12 {
			t.Errorf("cloud-metadata %s (scenario %q, columns %d, env %v, dmi %v)\n  python: rc=%d\n%s%s  go:     rc=%d\n%s%s",
				strings.Join(tc.Args, " "), tc.Scenario, tc.Columns, tc.Env, tc.DMI,
				tc.RC, indent("stdout", tc.Stdout), indent("stderr", tc.Stderr),
				rc, indent("stdout", stdout), indent("stderr", stderr))
		}
	}
	if failures > 12 {
		t.Errorf("%d of %d cases differ in total", failures, len(c.Cases))
	}
}

func indent(label, text string) string {
	if text == "" {
		return ""
	}
	return "    " + label + ": " + strings.ReplaceAll(strings.TrimRight(text, "\n"), "\n", "\n      ") + "\n"
}
