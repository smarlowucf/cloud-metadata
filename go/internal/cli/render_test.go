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

import "testing"

func TestRender(t *testing.T) {
	pairs := []pair{{"zone", "us-central1-a"}, {"name", "vm-1"}}
	tricky := []pair{{"a-b.c_d", "x & y <z> \"q\" \u00e9\n2"}}
	cases := []struct {
		name   string
		pairs  []pair
		format string
		want   string
	}{
		{"text", pairs, "text", "us-central1-a\nvm-1"},
		{"json", pairs, "json", "{\n  \"zone\": \"us-central1-a\",\n  \"name\": \"vm-1\"\n}"},
		{"xml", pairs, "xml", "<zone>us-central1-a</zone>\n<name>vm-1</name>"},
		{"tricky json", tricky, "json", "{\n  \"a-b.c_d\": \"x & y <z> \\\"q\\\" \\u00e9\\n2\"\n}"},
		{"tricky xml", tricky, "xml", "<a-b.c_d>x &amp; y &lt;z&gt; \"q\" \u00e9\n2</a-b.c_d>"},
		{"no pairs text", nil, "text", ""},
		{"no pairs json", nil, "json", "{}"},
		{"no pairs xml", nil, "xml", ""},
	}
	for _, tc := range cases {
		got, err := render(tc.pairs, tc.format)
		if err != nil || got != tc.want {
			t.Errorf("%s: got %q, %v, want %q", tc.name, got, err, tc.want)
		}
	}
}

func TestRenderRejectsBadXMLNames(t *testing.T) {
	for _, name := range []string{"", "0", "a b", "a:b", "a<b", "-a", "\u00e9"} {
		if _, err := render([]pair{{name, "v"}}, "xml"); err == nil {
			t.Errorf("%q must not be an XML element name", name)
		}
		if _, err := renderList([]string{"v"}, "xml", name); err == nil {
			t.Errorf("list: %q must not be an XML element name", name)
		}
	}
	if got, err := render([]pair{{"a b", "v"}}, "json"); err != nil || got != "{\n  \"a b\": \"v\"\n}" {
		t.Errorf("json accepts any name: %q, %v", got, err)
	}
}

func TestRenderList(t *testing.T) {
	cases := []struct {
		values []string
		format string
		want   string
	}{
		{[]string{"a", "b"}, "text", "a\nb"},
		{[]string{"a", "b"}, "json", "[\n  \"a\",\n  \"b\"\n]"},
		{[]string{"a<", "b"}, "xml", "<key>a&lt;</key>\n<key>b</key>"},
		{nil, "text", ""},
		{nil, "json", "[]"},
		{nil, "xml", ""},
	}
	for _, tc := range cases {
		got, err := renderList(tc.values, tc.format, "key")
		if err != nil || got != tc.want {
			t.Errorf("%q %s: got %q, %v, want %q", tc.values, tc.format, got, err, tc.want)
		}
	}
	if _, err := renderList(nil, "yaml", "key"); err == nil {
		t.Error("an unknown format must fail")
	}
	if _, err := render(nil, "yaml"); err == nil {
		t.Error("an unknown format must fail")
	}
}

func TestJoinOr(t *testing.T) {
	for in, want := range map[string]string{"text": "text", "text,json": "text or json", "text,json,xml": "text, json or xml"} {
		var items []string
		start := 0
		for i := 0; i <= len(in); i++ {
			if i == len(in) || in[i] == ',' {
				items = append(items, in[start:i])
				start = i + 1
			}
		}
		if got := joinOr(items); got != want {
			t.Errorf("joinOr(%v) = %q, want %q", items, got, want)
		}
	}
}
