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
	"encoding/json"
	"math"
	"os"
	"reflect"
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
		Query string `json:"quote_query"`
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

func TestFloatReprMatchesPythonExactly(t *testing.T) {
	for _, tc := range load(t).Floats {
		f := math.Float64frombits(tc.Bits)
		if got := FloatRepr(f); got != tc.Repr {
			t.Errorf("FloatRepr(%v) = %q, want %q", f, got, tc.Repr)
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
		if got := QuoteQuery(tc.Value); got != tc.Query {
			t.Errorf("QuoteQuery(%q) = %s, want %s", tc.Value, got, tc.Query)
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

func TestDecodeJSONRecordsDocumentOrder(t *testing.T) {
	value, orders, err := DecodeJSON(`{"z": 1, "a": {"y": 2, "b": [{"q": 1, "c": 2}]}, "m": {}}`)
	if err != nil {
		t.Fatal(err)
	}
	root := value.(map[string]any)
	inner := root["a"].(map[string]any)
	deep := inner["b"].([]any)[0].(map[string]any)
	if !reflect.DeepEqual(orders.Keys(root), []string{"z", "a", "m"}) ||
		!reflect.DeepEqual(orders.Keys(inner), []string{"y", "b"}) ||
		!reflect.DeepEqual(orders.Keys(deep), []string{"q", "c"}) {
		t.Errorf("orders: %v", orders)
	}
	got, err := EncodeWith(value, orders, false)
	if err != nil || got != `{"z":1,"a":{"y":2,"b":[{"q":1,"c":2}]},"m":{}}` {
		t.Errorf("EncodeWith = %s, %v", got, err)
	}
	// An object the document did not have is written sorted.
	built := map[string]any{"b": 1.0, "a": 2.0}
	if got, _ := EncodeWith(built, orders, false); got != `{"a":2,"b":1}` {
		t.Errorf("built object: %s", got)
	}
	if !reflect.DeepEqual(Orders(nil).Keys(built), []string{"a", "b"}) {
		t.Error("a nil Orders must sort")
	}
}

func TestDecodeJSONDuplicateKeyKeepsFirstPositionAndLastValue(t *testing.T) {
	value, orders, err := DecodeJSON(`{"a": 1, "b": 2, "a": 3}`)
	if err != nil {
		t.Fatal(err)
	}
	m := value.(map[string]any)
	if m["a"] != 3.0 || !reflect.DeepEqual(orders.Keys(m), []string{"a", "b"}) {
		t.Errorf("got %v %v", m, orders.Keys(m))
	}
}

func TestEncodeWritesNothingOnError(t *testing.T) {
	var e encoder
	if err := e.encode(struct{}{}, 0); err == nil {
		t.Error("want an error")
	}
}

func TestDecodeJSONKeepsLargeIntegersExact(t *testing.T) {
	value, _, err := DecodeJSON(`{
		"id": 1234567890123456789, "neg": -1234567890123456789, "huge": 12345678901234567890123,
		"safe": 9007199254740992, "over": 9007199254740993, "small": 42, "zero": -0,
		"float": 0.1, "whole": 1.0, "exp": 1e3, "list": [1, 12345678901234567890], "s": "1", "n": null, "b": true}`)
	if err != nil {
		t.Fatal(err)
	}
	obj := value.(map[string]any)
	for key, want := range map[string]any{
		"id":    json.Number("1234567890123456789"),
		"neg":   json.Number("-1234567890123456789"),
		"huge":  json.Number("12345678901234567890123"),
		"safe":  float64(9007199254740992),
		"over":  json.Number("9007199254740993"),
		"small": float64(42),
		"zero":  float64(0),
		"float": 0.1,
		"whole": 1.0,
		"exp":   1000.0,
		"s":     "1",
		"n":     nil,
		"b":     true,
	} {
		if obj[key] != want {
			t.Errorf("%s = %#v, want %#v", key, obj[key], want)
		}
	}
	list := obj["list"].([]any)
	if list[0] != float64(1) || list[1] != json.Number("12345678901234567890") {
		t.Errorf("list = %#v", list)
	}
	got, err := Encode(obj["id"], false)
	if err != nil || got != "1234567890123456789" {
		t.Errorf("Encode = %s, %v", got, err)
	}
}

func TestDecodeJSONOutOfRangeFloatIsInfinity(t *testing.T) {
	value, _, err := DecodeJSON("1e999")
	if err != nil || !math.IsInf(value.(float64), 1) {
		t.Errorf("got %v, %v", value, err)
	}
}

func TestDecodeJSONRejectsBadJSON(t *testing.T) {
	for _, body := range []string{"", "{", `{"a":}`, "1 2", `{"a":1}}`, "nope"} {
		if _, _, err := DecodeJSON(body); err == nil {
			t.Errorf("DecodeJSON(%q) succeeded", body)
		}
	}
}
