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
	"errors"
	"math"
	"os"
	"strings"
	"testing"
	"time"

	"github.com/smarlowucf/cloud-metadata/go/internal/errs"
	"github.com/smarlowucf/cloud-metadata/go/internal/httpx"
	"github.com/smarlowucf/cloud-metadata/go/internal/nettest"
	"github.com/smarlowucf/cloud-metadata/go/internal/spec"
)

func TestExitCode(t *testing.T) {
	for err, want := range map[error]int{
		errs.New(errs.ProviderNotDetected, "x"): ExitProvider,
		errs.New(errs.Usage, "x"):               ExitProvider,
		errs.New(errs.KeyNotAvailable, "x"):     ExitKey,
		errs.Unavailable(0, nil, "x"):           ExitIMDS,
		errs.Unavailable(500, nil, "x"):         ExitIMDS,
		errors.New("something else"):            ExitError,
	} {
		if got := ExitCode(err); got != want {
			t.Errorf("ExitCode(%v) = %d, want %d", err, got, want)
		}
	}
	if ExitOK != 0 || ExitError != 1 || ExitProvider != 2 || ExitKey != 3 || ExitIMDS != 4 || ExitUsage != 2 {
		t.Error("the exit codes are part of the interface")
	}
}

func TestParseSeconds(t *testing.T) {
	for text, want := range map[string]time.Duration{
		"2":        2 * time.Second,
		"0.5":      500 * time.Millisecond,
		" 5 ":      5 * time.Second,
		"1_0":      10 * time.Second,
		"1_000.5":  1000*time.Second + 500*time.Millisecond,
		"1e1":      10 * time.Second,
		".25":      250 * time.Millisecond,
		"3.":       3 * time.Second,
		"+4":       4 * time.Second,
		"1e-300":   1, // a zero timeout would mean no timeout at all
		"1e-10":    1,
		"inf":      time.Duration(math.MaxInt64),
		"Infinity": time.Duration(math.MaxInt64),
		"1e999":    time.Duration(math.MaxInt64),
		"1e30":     time.Duration(math.MaxInt64),
	} {
		got, ok := parseSeconds(text)
		if !ok || got != want {
			t.Errorf("parseSeconds(%q) = %v, %v; want %v", text, got, ok, want)
		}
	}
	for _, text := range []string{
		"", "abc", "0", "-1", "-0.5", "nan", "NaN", "-inf", "0x10", "0X1p3", "1__0", "_1", "1_", "1 0", "1,5", "--5", "1e", "e1", "1e-999",
	} {
		if got, ok := parseSeconds(text); ok {
			t.Errorf("parseSeconds(%q) = %v, want an error", text, got)
		}
	}
}

func TestMatchOption(t *testing.T) {
	options := []option{{"--timeout", true}, {"--time-zone", true}, {"--provider", true}}
	if o, ok, msg := matchOption(options, "--prov"); !ok || o.name != "--provider" || msg != "" {
		t.Errorf("a unique prefix: %v %v %q", o, ok, msg)
	}
	if o, ok, _ := matchOption(options, "--timeout"); !ok || o.name != "--timeout" {
		t.Errorf("an exact name wins over a longer one: %v %v", o, ok)
	}
	if o, ok, _ := matchOption(options, "--provider=x"); !ok || o.name != "--provider" {
		t.Errorf("a name with a value: %v %v", o, ok)
	}
	_, ok, msg := matchOption(options, "--tim")
	if ok || msg != "ambiguous option: --tim could match --timeout, --time-zone" {
		t.Errorf("an ambiguous prefix: %v %q", ok, msg)
	}
	for _, arg := range []string{"--nope", "--", "-p", "-", "x", "--=1"} {
		if _, ok, msg := matchOption(options, arg); ok || msg != "" {
			t.Errorf("%q: %v %q", arg, ok, msg)
		}
	}
}

func TestIsOptionLike(t *testing.T) {
	for arg, want := range map[string]bool{
		"--x": true, "-x": true, "-": false, "": false, "x": false, "-1": false, "-12": false,
		"-1.5": false, "-.5": false, "-1e5": true, "-x1": true, "--1": true, "1": false,
	} {
		if got := isOptionLike(arg); got != want {
			t.Errorf("isOptionLike(%q) = %v", arg, got)
		}
	}
}

func TestFormatUsageBranches(t *testing.T) {
	const prog = "cloud-metadata"
	if got := formatUsage(prog, []string{"[-h]"}, nil, 78); got != "usage: cloud-metadata [-h]" {
		t.Errorf("short: %q", got)
	}
	long := []string{"[--aaaaaaaaaaaa A]", "[--bbbbbbbbbbbb B]", "[--cccccccccccc C]", "[--dddddddddddd D]"}
	if got := formatUsage(prog, long, []string{"pos"}, 78); got !=
		"usage: cloud-metadata [--aaaaaaaaaaaa A] [--bbbbbbbbbbbb B] [--cccccccccccc C]\n"+
			"                      [--dddddddddddd D]\n                      pos" {
		t.Errorf("wrapped: %q", got)
	}
	if got := formatUsage(prog, nil, []string{"aaaaaaaaaaaaaaaaaaaa", "bbbbbbbbbbbbbbbbbbbb", "cccccccccccccccccccc", "dd"}, 78); got !=
		"usage: cloud-metadata aaaaaaaaaaaaaaaaaaaa bbbbbbbbbbbbbbbbbbbb\n                      cccccccccccccccccccc dd" {
		t.Errorf("positionals only: %q", got)
	}
	if got := formatUsage(prog, nil, nil, 5); got != "usage: cloud-metadata" {
		t.Errorf("nothing to wrap: %q", got)
	}
	// With a long program name, the name is on a line of its own.
	if got := formatUsage("a-very-long-program-name-indeed", []string{"[-h]", "[--x X]"}, []string{"y"}, 40); got !=
		"usage: a-very-long-program-name-indeed\n       [-h] [--x X] y" {
		t.Errorf("long name: %q", got)
	}
	if got := formatUsage("a-very-long-program-name-indeed", []string{"[-h]", "[--aaaaaaaaaa A]", "[--bbbbbbbbbb B]"}, []string{"y"}, 40); got !=
		"usage: a-very-long-program-name-indeed\n       [-h] [--aaaaaaaaaa A]\n       [--bbbbbbbbbb B]\n       y" {
		t.Errorf("long name, many parts: %q", got)
	}
}

func TestWrapWords(t *testing.T) {
	for _, tc := range []struct {
		text  string
		width int
		want  []string
	}{
		{"", 10, nil},
		{"  \n ", 10, nil},
		{"one two three", 7, []string{"one two", "three"}},
		{"one  two\tthree", 100, []string{"one two three"}},
		{"for example private-ipv4", 22, []string{"for example private-", "ipv4"}},
		{"x-1 a--b -x y-", 100, []string{"x-1 a--b -x y-"}},
		{"unbreakableunbreakable ok", 5, []string{"unbreakableunbreakable", "ok"}},
	} {
		got := wrapWords(tc.text, tc.width)
		if strings.Join(got, "|") != strings.Join(tc.want, "|") {
			t.Errorf("wrapWords(%q, %d) = %q, want %q", tc.text, tc.width, got, tc.want)
		}
	}
	if got := hyphenChunks("a-b-cd"); strings.Join(got, "|") != "a-|b-|cd" {
		t.Errorf("hyphenChunks: %q", got)
	}
}

func TestFormatSectionsMovesALongInvocationToItsOwnLine(t *testing.T) {
	got := formatSections([]helpSection{{"options", []helpEntry{
		{"-h", "short", 2},
		{"--a-rather-long-option NAME", "explains itself", 2},
	}}}, 78)
	// The same layout as argparse's HelpFormatter gives for these two options.
	want := "options:\n  -h                    short\n  --a-rather-long-option NAME\n                        explains itself\n"
	if got != want {
		t.Errorf("got %q, want %q", got, want)
	}
}

func TestColumnsFromTheEnvironment(t *testing.T) {
	for value, want := range map[string]int{"100": 100, "10": 10, "abc": -1, "0": -1, "-5": -1, "": -1} {
		t.Run(value, func(t *testing.T) {
			t.Setenv("COLUMNS", value)
			got := terminalColumns()
			if want == -1 {
				// Not usable: the terminal size, or 80 if stdout is not a terminal.
				if got < 1 {
					t.Errorf("got %d", got)
				}
				return
			}
			if got != want {
				t.Errorf("got %d, want %d", got, want)
			}
		})
	}
	t.Setenv("COLUMNS", "5")
	if textWidth() != 11 {
		t.Errorf("textWidth = %d; argparse never goes below 11", textWidth())
	}
	t.Setenv("COLUMNS", "100")
	if textWidth() != 98 {
		t.Errorf("textWidth = %d", textWidth())
	}
}

// Main runs the tool with the real streams and the built-in providers.
func TestMainWiresTheRealStreamsAndProviders(t *testing.T) {
	stdout, err := os.CreateTemp(t.TempDir(), "stdout")
	if err != nil {
		t.Fatal(err)
	}
	stderr, err := os.CreateTemp(t.TempDir(), "stderr")
	if err != nil {
		t.Fatal(err)
	}
	oldOut, oldErr := os.Stdout, os.Stderr
	os.Stdout, os.Stderr = stdout, stderr
	defer func() { os.Stdout, os.Stderr = oldOut, oldErr }()
	code := Main([]string{"keys", "--provider", "oracle"})
	badCode := Main([]string{"get", "x", "--provider", "nope"})
	os.Stdout, os.Stderr = oldOut, oldErr
	out, _ := os.ReadFile(stdout.Name())
	errText, _ := os.ReadFile(stderr.Name())
	if code != 0 || badCode != ExitProvider ||
		!strings.HasPrefix(string(out), "instance-id\ninstance-type\nregion\n") ||
		!strings.Contains(string(errText), "unknown provider 'nope'") {
		t.Errorf("codes %d %d, stdout %q, stderr %q", code, badCode, out, errText)
	}
}

// What Go does differently from Python. See DESIGN.md.
func runScenario(t *testing.T, routes []nettest.Route, args ...string) (string, string, int) {
	t.Helper()
	registry, err := spec.Builtins()
	if err != nil {
		t.Fatal(err)
	}
	var out, errOut bytes.Buffer
	app := &App{
		Registry: registry, Client: httpx.NewWithTransport(nettest.NewScenario(routes)),
		Stdout: &out, Stderr: &errOut,
		Getenv: func(string) (string, bool) { return "", false },
	}
	rc := app.Run(args)
	return out.String(), errOut.String(), rc
}

func googleDoc(body string) []nettest.Route {
	return []nettest.Route{{
		Method: "GET", URL: "http://metadata.google.internal/computeMetadata/v1/instance/?recursive=true",
		Outcomes: []nettest.Outcome{{Status: 200, Body: body}},
	}}
}

func TestQueryPrintsAFloatWithNoFractionAsAnInteger(t *testing.T) {
	// Python prints 2.0 here. The JMESPath library needs a float64 for every
	// number, and a float64 does not remember that the source had a ".0".
	out, _, rc := runScenario(t, googleDoc(`{"zone": 2.0, "image": 1.5, "id": 7}`),
		"query", "@", "--provider", "google")
	want := "{\n  \"zone\": 2,\n  \"image\": 1.5,\n  \"id\": 7\n}\n"
	if rc != 0 || out != want {
		t.Errorf("rc %d, stdout %q, want %q", rc, out, want)
	}
	// raw does not use the library, so it writes the number as Python does.
	out, _, rc = runScenario(t, googleDoc(`{"zone": 2.0, "image": 1.50, "id": 7}`), "raw", "--provider", "google")
	want = "{\n  \"zone\": 2.0,\n  \"image\": 1.5,\n  \"id\": 7\n}\n"
	if rc != 0 || out != want {
		t.Errorf("raw: rc %d, stdout %q, want %q", rc, out, want)
	}
}

func TestQueryAcceptsTheCommunityFunctionsThatPythonRejects(t *testing.T) {
	out, _, rc := runScenario(t, googleDoc(`{"name": "Example-VM"}`),
		"query", "upper(name)", "--provider", "google")
	if rc != 0 || out != "EXAMPLE-VM\n" {
		t.Errorf("rc %d, stdout %q", rc, out)
	}
}

func TestQueryObjectsBuiltByAnExpressionAreSorted(t *testing.T) {
	// Python writes them in the order of the expression.
	out, _, _ := runScenario(t, googleDoc(`{"b": 1, "a": 2}`),
		"query", "{second: b, first: a}", "--provider", "google")
	if out != "{\n  \"first\": 2,\n  \"second\": 1\n}\n" {
		t.Errorf("stdout %q", out)
	}
	// An object that comes from the document keeps its order.
	out, _, _ = runScenario(t, googleDoc(`{"x": {"b": 1, "a": 2}}`), "query", "x", "--provider", "google")
	if out != "{\n  \"b\": 1,\n  \"a\": 2\n}\n" {
		t.Errorf("stdout %q", out)
	}
}
