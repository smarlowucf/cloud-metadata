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

package functions

import (
	"encoding/json"
	"os"
	"reflect"
	"sort"
	"strings"
	"testing"

	"github.com/smarlowucf/cloud-metadata/go/internal/errs"
	"github.com/smarlowucf/cloud-metadata/go/internal/pycompat"
	"github.com/smarlowucf/cloud-metadata/go/internal/spec"
)

type testCase struct {
	Expr string          `json:"expr"`
	Data json.RawMessage `json:"data"`
	OK   bool            `json:"ok"`
	// JSON is what Python's json.dumps(separators=(",", ":")) made of the result.
	JSON  string `json:"json"`
	Error string `json:"error"`
	Why   string `json:"why"`
}

// The expected results come from the Python implementation:
// go/scripts/gen_functions_corpus.py.
func loadCases(t *testing.T) []testCase {
	t.Helper()
	raw, err := os.ReadFile("testdata/cases.json")
	if err != nil {
		t.Fatal(err)
	}
	var cases []testCase
	if err := json.Unmarshal(raw, &cases); err != nil {
		t.Fatal(err)
	}
	return cases
}

// Where the Go JMESPath library cannot match Python. Each entry says how the
// result may differ; any other difference fails the test.
const (
	// The library ranges over a Go map for an object wildcard, so the order of
	// the results changes from run to run. The same results must come back.
	anyOrder = "any order"
	// The library has the function and Python's jmespath does not (the
	// JMESPath Community extensions). Go accepts more.
	goOnly = "go only"
	// A string that holds an integer beyond 2^53 becomes a float64.
	bigFromString = "big integer from a string"
)

var knownDifferences = map[string]string{
	"*":                         anyOrder,
	"nested.*":                  anyOrder,
	"nested.*.z":                anyOrder,
	"*.id":                      anyOrder,
	"zip(tags, nums)":           goOnly,
	"split(name, '-')":          goOnly,
	"trim(name)":                goOnly,
	"lower(name)":               goOnly,
	"upper(name)":               goOnly,
	"replace(name, '-', '_')":   goOnly,
	"to_number(to_string(big))": bigFromString,
}

// sameElements reports whether two JSON arrays have the same elements in any
// order.
func sameElements(a, b string) bool {
	var left, right []json.RawMessage
	if json.Unmarshal([]byte(a), &left) != nil || json.Unmarshal([]byte(b), &right) != nil ||
		len(left) != len(right) {
		return false
	}
	texts := func(items []json.RawMessage) []string {
		out := make([]string, len(items))
		for i, item := range items {
			out[i] = string(item)
		}
		sort.Strings(out)
		return out
	}
	return reflect.DeepEqual(texts(left), texts(right))
}

func TestMatchesPython(t *testing.T) {
	cases := loadCases(t)
	if len(cases) < 4000 {
		t.Fatalf("only %d cases: is the corpus complete?", len(cases))
	}
	failures := 0
	for _, tc := range cases {
		data, orders, err := pycompat.DecodeJSON(string(tc.Data))
		if err != nil {
			t.Fatalf("%s: %v", tc.Data, err)
		}
		got, err := Search(tc.Expr, data, orders)
		var have, problem string
		if err == nil {
			have, _ = pycompat.EncodeWith(got, orders, false)
		}
		switch known := knownDifferences[tc.Expr]; {
		case known == anyOrder:
			if err != nil || !sameElements(have, tc.JSON) {
				problem = "the results are not the same elements"
			}
		case known == goOnly:
			if tc.OK || err != nil {
				problem = "expected Python to fail and Go to succeed"
			}
		case known == bigFromString:
			if err != nil || have != "1.2345678901234567e+19" {
				problem = "expected a float64, got " + have
			}
		case tc.OK && err != nil:
			problem = "Go returned an error: " + err.Error()
		case !tc.OK && err == nil:
			problem = "Python raised " + tc.Error
		case !tc.OK && !errs.Is(err, errs.Usage):
			problem = "the error is not a Usage error"
		case tc.OK && have != tc.JSON:
			problem = "results differ"
		}
		if problem != "" {
			if failures++; failures <= 20 {
				t.Errorf("%s on %s %s\n  %s\n  python: %s\n  go:     %s", tc.Expr, tc.Data, tc.Why, problem, tc.JSON, have)
			}
		}
	}
	if failures > 20 {
		t.Errorf("%d cases differ in total", failures)
	}
}

func TestCorpusExercisesEveryFunctionAndOutcome(t *testing.T) {
	counts := map[string]int{}
	for _, tc := range loadCases(t) {
		for _, name := range []string{"basename", "strip_zone_suffix", "first_ipv6", "ipv6_private", "ipv6_public", "image_urn"} {
			if !strings.Contains(tc.Expr, name+"(") {
				continue
			}
			counts[name+" ok"] += btoi(tc.OK)
			counts[name+" error"] += btoi(!tc.OK)
			if tc.OK && tc.JSON != "null" {
				counts[name+" value"]++
			}
			if tc.OK && tc.JSON == "null" {
				counts[name+" null"]++
			}
		}
	}
	for _, name := range []string{"basename", "strip_zone_suffix", "first_ipv6", "ipv6_private", "ipv6_public", "image_urn"} {
		for _, outcome := range []string{" value", " null", " error"} {
			// A corpus that never returns a value, or never fails, tests nothing.
			if counts[name+outcome] < 2 {
				t.Errorf("%s%s has only %d cases", name, outcome, counts[name+outcome])
			}
		}
	}
}

func btoi(b bool) int {
	if b {
		return 1
	}
	return 0
}

func TestBuiltinExpressionsAllCompile(t *testing.T) {
	reg, err := spec.Builtins()
	if err != nil {
		t.Fatal(err)
	}
	checked := 0
	for _, s := range reg.Specs() {
		for key, mapping := range s.Keys {
			if mapping.Expression == nil {
				continue
			}
			checked++
			if err := Compile(*mapping.Expression); err != nil {
				t.Errorf("%s %s: %v", s.Name, key, err)
			}
		}
	}
	if checked < 10 {
		t.Errorf("only %d expressions checked", checked)
	}
}

func TestDirectFunctions(t *testing.T) {
	if got := Basename("projects/1/zones/us-central1-a/"); got != "us-central1-a" {
		t.Errorf("Basename = %q", got)
	}
	if got := StripZoneSuffix("us-central1-a"); got != "us-central1" {
		t.Errorf("StripZoneSuffix = %q", got)
	}
	if got := FirstIPv6("[fd00::1] 2408::1/64"); got != "fd00::1" {
		t.Errorf("FirstIPv6 = %v", got)
	}
	if got := IPv6Private([]any{"2408::1", "fd00::2/96"}); got != "fd00::2" {
		t.Errorf("IPv6Private = %v", got)
	}
	if got := IPv6Public("fd00::1 2408::1"); got != "2408::1" {
		t.Errorf("IPv6Public = %v", got)
	}
	if got := FirstIPv6("no address here"); got != nil {
		t.Errorf("FirstIPv6 = %v, want nil", got)
	}
}

func TestSearchErrorsAreUsageErrors(t *testing.T) {
	for _, expression := range []string{"a.[", "unknown_function(@)", "basename(@, @)", "length(`1`)"} {
		_, err := Search(expression, map[string]any{}, nil)
		if !errs.Is(err, errs.Usage) || !strings.HasPrefix(err.Error(), "invalid expression '"+expression+"': ") {
			t.Errorf("Search(%q): got %v", expression, err)
		}
	}
	if err := Compile("a.["); !errs.Is(err, errs.Usage) {
		t.Errorf("Compile: got %v", err)
	}
	if err := Compile("basename(a)"); err != nil {
		t.Errorf("Compile: %v", err)
	}
}

func run(t *testing.T, document, expression string) string {
	t.Helper()
	data, orders, err := pycompat.DecodeJSON(document)
	if err != nil {
		t.Fatal(err)
	}
	got, err := Search(expression, data, orders)
	if err != nil {
		t.Fatalf("%s: %v", expression, err)
	}
	text, err := pycompat.EncodeWith(got, orders, false)
	if err != nil {
		t.Fatal(err)
	}
	return text
}

const ordered = `{"z": 1, "a": {"y": 2, "b": 3}, "m": [1], "x": {"q": 1, "p": 2}, "w": {"p": 9, "r": 3}, "e": {}}`

func TestObjectFunctionsKeepDocumentOrder(t *testing.T) {
	for expression, want := range map[string]string{
		"keys(@)":               `["z","a","m","x","w","e"]`,
		"keys(a)":               `["y","b"]`,
		"keys(e)":               `[]`,
		"values(a)":             `[2,3]`,
		"values(@)[1]":          `{"y":2,"b":3}`,
		"a":                     `{"y":2,"b":3}`,
		"[a, x]":                `[{"y":2,"b":3},{"q":1,"p":2}]`,
		"to_string(a)":          `"{\"y\":2,\"b\":3}"`,
		"to_string(m)":          `"[1]"`,
		"to_string(z)":          `"1"`,
		"to_string('text')":     `"text"`,
		"to_string(`null`)":     `"null"`,
		"merge(x, w)":           `{"q":1,"p":9,"r":3}`,
		"merge(w, x)":           `{"p":2,"r":3,"q":1}`,
		"merge(x)":              `{"q":1,"p":2}`,
		"merge(a, `{\"c\":1}`)": `{"y":2,"b":3,"c":1}`,
		"keys(merge(x, w))":     `["q","p","r"]`,
	} {
		if got := run(t, ordered, expression); got != want {
			t.Errorf("%s = %s, want %s", expression, got, want)
		}
	}
}

// An object that an expression builds has no document order, so it is written
// sorted. Python writes it in the order of the expression.
func TestObjectsBuiltByExpressionsAreSorted(t *testing.T) {
	if got := run(t, ordered, "{b: z, a: z}"); got != `{"a":1,"b":1}` {
		t.Errorf("got %s", got)
	}
}

func TestObjectFunctionsWithoutOrders(t *testing.T) {
	data := map[string]any{"b": 1.0, "a": 2.0}
	got, err := Search("keys(@)", data, nil)
	if err != nil || !reflect.DeepEqual(got, []any{"a", "b"}) {
		t.Errorf("keys: %v, %v", got, err)
	}
	got, err = Search("merge(@, `{\"c\": 3}`)", data, nil)
	if err != nil || !reflect.DeepEqual(got, map[string]any{"a": 2.0, "b": 1.0, "c": 3.0}) {
		t.Errorf("merge: %v, %v", got, err)
	}
}

func TestObjectFunctionsRejectOtherTypes(t *testing.T) {
	for _, expression := range []string{"keys(m)", "values(z)", "merge(m)", "merge()", "keys()"} {
		data, orders, _ := pycompat.DecodeJSON(ordered)
		if _, err := Search(expression, data, orders); !errs.Is(err, errs.Usage) {
			t.Errorf("%s: got %v", expression, err)
		}
	}
}

func TestLargeIntegersStayExact(t *testing.T) {
	document := `{"id": 1234567890123456789, "list": [12345678901234567890], "n": 5, "s": "text"}`
	for expression, want := range map[string]string{
		"id":                    `1234567890123456789`,
		"list[0]":               `12345678901234567890`,
		"to_string(id)":         `"1234567890123456789"`,
		"to_string(@)":          `"{\"id\":1234567890123456789,\"list\":[12345678901234567890],\"n\":5,\"s\":\"text\"}"`,
		"to_number(id)":         `1234567890123456789`,
		"type(id)":              `"number"`,
		"type(n)":               `"number"`,
		"type(s)":               `"string"`,
		"to_number(n)":          `5`,
		"to_number('12')":       `12`,
		"to_number(s)":          `null`,
		"[id, n]":               `[1234567890123456789,5]`,
		"{a: id}":               `{"a":1234567890123456789}`,
		"id == `1`":             `false`,
		"contains([id], id)":    `true`,
		"length(to_string(id))": `19`,
	} {
		if got := run(t, document, expression); got != want {
			t.Errorf("%s = %s, want %s", expression, got, want)
		}
	}
}

func TestBigNumberFuncNeedsALibraryFunction(t *testing.T) {
	defer func() {
		if recover() == nil {
			t.Error("a missing library function must panic, so that a library change is noticed")
		}
	}()
	bigNumberFunc("no_such_function", func(json.Number) any { return nil })
}

func TestSameElements(t *testing.T) {
	for _, tc := range []struct {
		a, b string
		want bool
	}{
		{`[1,2,3]`, `[3,1,2]`, true},
		{`["a",{"k":1}]`, `[{"k":1},"a"]`, true},
		{`[]`, `[]`, true},
		{`[1,2,3]`, `[1,2,4]`, false},
		{`[1,2]`, `[1,2,2]`, false},
		{`[1,1,2]`, `[1,2,2]`, false},
		{`[{"k":1}]`, `[{"k":2}]`, false},
		{`{"a":1}`, `[1]`, false},
		{`not json`, `[1]`, false},
	} {
		if got := sameElements(tc.a, tc.b); got != tc.want {
			t.Errorf("sameElements(%s, %s) = %v", tc.a, tc.b, got)
		}
	}
}
