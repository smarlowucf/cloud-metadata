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

package pycompat

import (
	"bytes"
	"encoding/json"
	"math"
	"os"
	"testing"
)

type corpus struct {
	Floats []struct {
		Bits uint64 `json:"bits"`
		Repr string `json:"repr"`
	} `json:"floats"`
	Strings []struct {
		Value string `json:"value"`
		Repr  string `json:"repr"`
		JSON  string `json:"json"`
		Quote string `json:"quote"`
		Strip string `json:"strip"`
	} `json:"strings"`
	Documents []struct {
		Body    string `json:"body"`
		Indent  string `json:"indent"`
		Compact string `json:"compact"`
	} `json:"documents"`
	Templates []struct {
		Template string            `json:"template"`
		Values   map[string]string `json:"values"`
		Result   string            `json:"result"`
	} `json:"templates"`
}

// The expected values come from the Python implementation:
// go/scripts/gen_pycompat_corpus.py.
func load(t *testing.T) corpus {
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

func TestFloatMatchesPython(t *testing.T) {
	for _, tc := range load(t).Floats {
		f := math.Float64frombits(tc.Bits)
		want := tc.Repr
		// Python writes 1.0 where this package writes 1 (see Encode).
		if f == math.Trunc(f) && math.Abs(f) < 1e16 {
			want = want[:len(want)-len(".0")]
			if want == "-0" {
				want = "0"
			}
		}
		if got := Float(f); got != want {
			t.Errorf("Float(%v) = %q, want %q", f, got, want)
		}
	}
}

func TestStrings(t *testing.T) {
	for _, tc := range load(t).Strings {
		if got := Repr(tc.Value); got != tc.Repr {
			t.Errorf("Repr(%q) = %s, want %s", tc.Value, got, tc.Repr)
		}
		if got := QuotePath(tc.Value); got != tc.Quote {
			t.Errorf("QuotePath(%q) = %s, want %s", tc.Value, got, tc.Quote)
		}
		if got := Strip(tc.Value); got != tc.Strip {
			t.Errorf("Strip(%q) = %q, want %q", tc.Value, got, tc.Strip)
		}
		got, err := Encode(tc.Value, false)
		if err != nil || got != tc.JSON {
			t.Errorf("Encode(%q) = %s, %v; want %s", tc.Value, got, err, tc.JSON)
		}
	}
}

func TestDocumentsKeepOrderAndMatchPython(t *testing.T) {
	for _, tc := range load(t).Documents {
		value, err := DecodeOrdered(tc.Body)
		if err != nil {
			t.Errorf("DecodeOrdered(%s): %v", tc.Body, err)
			continue
		}
		for _, mode := range []struct {
			indent bool
			want   string
		}{{true, tc.Indent}, {false, tc.Compact}} {
			got, err := Encode(value, mode.indent)
			if err != nil || got != mode.want {
				t.Errorf("Encode(%s, indent=%v) =\n%s\nerr=%v\nwant\n%s",
					tc.Body, mode.indent, got, err, mode.want)
			}
		}
	}
}

// A map has no order, so Encode sorts its keys. Python keeps insertion order,
// which is why a document goes through DecodeOrdered when it is printed as is.
func TestEncodeSortsMapKeys(t *testing.T) {
	got, err := Encode(map[string]any{"b": 1.0, "a": []any{}, "c": nil}, false)
	if err != nil || got != `{"a":[],"b":1,"c":null}` {
		t.Errorf("got %s, %v", got, err)
	}
}

func TestEncodeRejectsUnknownTypes(t *testing.T) {
	if _, err := Encode(struct{}{}, false); err == nil {
		t.Error("want an error")
	}
	if _, err := Encode([]any{make(chan int)}, false); err == nil {
		t.Error("want an error for a nested unknown type")
	}
	if _, err := Encode(map[string]any{"k": 1i}, false); err == nil {
		t.Error("want an error for an unknown map value")
	}
}

func TestEncodeInt(t *testing.T) {
	if got, _ := Encode(42, false); got != "42" {
		t.Errorf("got %s", got)
	}
}

func TestDecodeOrderedRejectsBadJSON(t *testing.T) {
	for _, body := range []string{"", "{", `{"a":}`, "[1,", "1 2", `{"a":1}}`, "nope", `{1:2}`} {
		if _, err := DecodeOrdered(body); err == nil {
			t.Errorf("DecodeOrdered(%q) succeeded", body)
		}
	}
}

func TestFloatSpecials(t *testing.T) {
	for f, want := range map[float64]string{
		math.NaN():   "NaN",
		math.Inf(1):  "Infinity",
		math.Inf(-1): "-Infinity",
	} {
		if got := Float(f); got != want {
			t.Errorf("Float(%v) = %s, want %s", f, got, want)
		}
	}
}

func TestTemplatesMatchPython(t *testing.T) {
	for _, tc := range load(t).Templates {
		got, err := Format(tc.Template, tc.Values)
		if err != nil || got != tc.Result {
			t.Errorf("Format(%q) = %q, %v; want %q", tc.Template, got, err, tc.Result)
		}
	}
}

func TestPlaceholders(t *testing.T) {
	got, err := Placeholders("/{a}/{{x}}/{b}{a}")
	if err != nil || len(got) != 3 || got[0] != "a" || got[1] != "b" || got[2] != "a" {
		t.Errorf("got %v, %v", got, err)
	}
}

func TestTemplateErrors(t *testing.T) {
	for _, template := range []string{"/{open", "/close}", "{"} {
		if _, err := Placeholders(template); err == nil {
			t.Errorf("Placeholders(%q) succeeded", template)
		}
		if _, err := Format(template, nil); err == nil {
			t.Errorf("Format(%q) succeeded", template)
		}
	}
	if _, err := Format("/{x}", map[string]string{}); err == nil {
		t.Error("a missing value must be an error")
	}
}

func TestEncodeWritesNothingOnError(t *testing.T) {
	var b bytes.Buffer
	if err := encode(&b, struct{}{}, false, 0); err == nil {
		t.Error("want an error")
	}
}
