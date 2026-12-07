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

package spec

import (
	"os"
	"path/filepath"
	"reflect"
	"regexp"
	"strings"
	"testing"
	"testing/fstest"

	"github.com/smarlowucf/cloud-metadata/go/internal/errs"
)

const pythonRoot = "../../../src/cloud_metadata/providers"

func str(s string) *string { return &s }

func mustBuiltins(t *testing.T) *Registry {
	t.Helper()
	reg, err := Builtins()
	if err != nil {
		t.Fatal(err)
	}
	return reg
}

func TestBuiltinsLoadInDetectionOrder(t *testing.T) {
	got := mustBuiltins(t).Names()
	want := []string{"amazon", "microsoft", "google", "oracle", "alibaba"}
	if !reflect.DeepEqual(got, want) {
		t.Errorf("got %v, want %v", got, want)
	}
}

// The Go tree holds a copy of the data, so a change to the Python files that
// was not synced must fail here.
func TestEmbeddedDataMatchesPythonPackage(t *testing.T) {
	original := filepath.Join(pythonRoot, "data")
	if _, err := os.Stat(original); err != nil {
		t.Skipf("Python package not present: %v", err)
	}
	copies, err := embedded.ReadDir("data")
	if err != nil {
		t.Fatal(err)
	}
	origEntries, err := os.ReadDir(original)
	if err != nil {
		t.Fatal(err)
	}
	if len(copies) != len(origEntries) {
		t.Fatalf("%d embedded files, %d originals: run go/scripts/sync-data.sh", len(copies), len(origEntries))
	}
	for _, entry := range origEntries {
		want, err := os.ReadFile(filepath.Join(original, entry.Name()))
		if err != nil {
			t.Fatal(err)
		}
		got, err := embedded.ReadFile("data/" + entry.Name())
		if err != nil || string(got) != string(want) {
			t.Errorf("%s differs from the Python package: run go/scripts/sync-data.sh", entry.Name())
		}
	}
}

func TestStandardKeysMatchPython(t *testing.T) {
	source, err := os.ReadFile(filepath.Join(pythonRoot, "_spec.py"))
	if err != nil {
		t.Skipf("Python package not present: %v", err)
	}
	block := regexp.MustCompile(`(?s)STANDARD_KEYS = \((.*?)\)`).FindSubmatch(source)
	if block == nil {
		t.Fatal("STANDARD_KEYS not found in _spec.py")
	}
	var want []string
	for _, m := range regexp.MustCompile(`"([^"]+)"`).FindAllSubmatch(block[1], -1) {
		want = append(want, string(m[1]))
	}
	if !reflect.DeepEqual(StandardKeys, want) {
		t.Errorf("StandardKeys = %v, Python has %v", StandardKeys, want)
	}
}

func TestBuiltinInvariants(t *testing.T) {
	for _, s := range mustBuiltins(t).Specs() {
		if len(s.Documents) == 0 || len(s.BaseURLs) == 0 || len(s.Probes) == 0 || len(s.DMIMatch) == 0 {
			t.Errorf("%s: documents, base_urls, probes and dmi_match must not be empty", s.Name)
		}
		for key := range s.Keys {
			// Only EC2 has an architecture, and only Google has a project, so
			// these are not standard keys.
			extra := (s.Name == "amazon" && key == "architecture") ||
				(s.Name == "google" && (key == "project-id" || key == "numeric-project-id"))
			if !contains(StandardKeys, key) && !extra {
				t.Errorf("%s: key %q is not a standard key", s.Name, key)
			}
		}
		for _, m := range s.DMIMatch {
			if m != strings.ToLower(m) {
				t.Errorf("%s: dmi_match %q must be lower case", s.Name, m)
			}
		}
	}
}

func TestSpecificBuiltinValues(t *testing.T) {
	reg := mustBuiltins(t)
	amazon, _ := reg.Get("amazon")
	if amazon.Auth == nil || amazon.Auth.Method != "PUT" || amazon.Auth.ApplyHeader != "X-aws-ec2-metadata-token" {
		t.Errorf("amazon auth: %+v", amazon.Auth)
	}
	if amazon.Documents[0].Name != "identity" {
		t.Errorf("amazon primary document is %q", amazon.Documents[0].Name)
	}
	if m := amazon.Keys["instance-id"]; m.Document != "identity" || m.Expression == nil || *m.Expression != "instanceId" {
		t.Errorf("amazon instance-id: %+v", m)
	}
	if m := amazon.Keys["private-ipv4"]; m.Expression != nil {
		t.Errorf("a text document key must have no expression: %+v", m)
	}
	alibaba, _ := reg.Get("alibaba")
	ipv6s, _ := alibaba.Document("ipv6s")
	if ipv6s.Params["mac"] != "mac" || !strings.Contains(ipv6s.Path, "{mac}") {
		t.Errorf("alibaba ipv6s: %+v", ipv6s)
	}
}

func TestGoogleProjectAndBaseURLs(t *testing.T) {
	google, err := mustBuiltins(t).Get("google")
	if err != nil {
		t.Fatal(err)
	}
	wantURLs := []string{
		"http://metadata.google.internal", "http://169.254.169.254",
		"http://[fd20:ce::254]", "http://[::ffff:169.254.169.254]",
	}
	if !reflect.DeepEqual(google.BaseURLs, wantURLs) {
		t.Errorf("base URLs %v, want %v", google.BaseURLs, wantURLs)
	}
	if primary, _ := google.PrimaryDocument(); primary != "instance" {
		t.Errorf("primary document is %q, want instance", primary)
	}
	project, ok := google.Document("project")
	if !ok || project.Format != FormatJSON || project.Path != "/computeMetadata/{api_version}/project/?recursive=true" {
		t.Errorf("project document: %+v", project)
	}
	for key, expression := range map[string]string{"project-id": "projectId", "numeric-project-id": "numericProjectId"} {
		if m := google.Keys[key]; m.Document != "project" || m.Expression == nil || *m.Expression != expression {
			t.Errorf("%s: %+v", key, m)
		}
	}
	names := google.KeyNames()
	if got := names[len(names)-2:]; !reflect.DeepEqual(got, []string{"numeric-project-id", "project-id"}) {
		t.Errorf("the extra keys come last, sorted: %v", got)
	}
}

func valid() *Spec {
	return &Spec{
		Name:     "fake",
		BaseURLs: []string{"http://169.254.169.254"},
		Probes:   []Probe{{Path: "/"}},
		Auth:     &Auth{Method: "PUT", Path: "/token", ApplyHeader: "X-Token"},
		Documents: []Document{
			{Name: "mac", Path: "/mac", Format: FormatText},
			{Name: "nic", Path: "/nic/{mac}", Format: FormatJSON, Params: map[string]string{"mac": "mac"}},
		},
		Keys: map[string]KeyMapping{"instance-id": {Document: "nic", Expression: str("id")}},
	}
}

func TestValidSpec(t *testing.T) {
	if err := valid().Validate(); err != nil {
		t.Fatal(err)
	}
}

func TestValidationErrors(t *testing.T) {
	cases := []struct {
		name   string
		mutate func(*Spec)
		want   string
	}{
		{"empty name", func(s *Spec) { s.Name = "" }, "name: must be a non-empty string"},
		{"blank name", func(s *Spec) { s.Name = " \t" }, "name:"},
		{"https url", func(s *Spec) { s.BaseURLs = []string{"http://a", "https://b"} }, "base_urls[1]: must be an http URL, got 'https://b'"},
		{"no host", func(s *Spec) { s.BaseURLs = []string{"http://"} }, "base_urls[0]"},
		{"bad url", func(s *Spec) { s.BaseURLs = []string{"http://[::1"} }, "base_urls[0]"},
		{"probe path", func(s *Spec) { s.Probes = []Probe{{Path: "x"}} }, "probes[0].path: must start with '/'"},
		{"probe full url", func(s *Spec) { s.Probes = []Probe{{Path: "http://x/"}} }, "probes[0].path"},
		{"auth method", func(s *Spec) { s.Auth.Method = "DELETE" }, "auth.method: must be one of [GET POST PUT], got 'DELETE'"},
		{"auth path", func(s *Spec) { s.Auth.Path = "t" }, "auth.path"},
		{"auth header", func(s *Spec) { s.Auth.ApplyHeader = "  " }, "auth.apply_header"},
		{"document format", func(s *Spec) { s.Documents[0].Format = "xml" }, "documents['mac'].format: must be one of [json text], got 'xml'"},
		{"document path", func(s *Spec) { s.Documents[0].Path = "mac" }, "documents['mac'].path"},
		{"placeholder without param", func(s *Spec) { s.Documents[1].Params = map[string]string{} }, "documents['nic'].params: placeholders ['mac'] in the path do not match params []"},
		{"param without placeholder", func(s *Spec) { s.Documents[0].Params = map[string]string{"x": "mac"} }, "documents['mac'].params"},
		{"bad template", func(s *Spec) { s.Documents[0].Path = "/{open" }, "documents['mac'].path"},
		{"param unknown document", func(s *Spec) { s.Documents[1].Params["mac"] = "nope" }, "params['mac']: unknown document 'nope'"},
		{"param json document", func(s *Spec) {
			s.Documents[0].Format = FormatJSON
		}, "params['mac']: document 'mac' must be a text document"},
		{"param self", func(s *Spec) {
			s.Documents[0] = Document{Name: "mac", Path: "/{mac}", Format: FormatText, Params: map[string]string{"mac": "mac"}}
		}, "documents['mac'].params: depends on itself"},
		{"param cycle", func(s *Spec) {
			s.Documents = []Document{
				{Name: "a", Path: "/{b}", Format: FormatText, Params: map[string]string{"b": "b"}},
				{Name: "b", Path: "/{a}", Format: FormatText, Params: map[string]string{"a": "a"}},
			}
			s.Keys = nil
		}, "depends on itself"},
		{"key unknown document", func(s *Spec) { s.Keys["region"] = KeyMapping{Document: "missing"} }, "keys['region']: unknown document 'missing'"},
		{"identity name", func(s *Spec) { s.Identities = []Identity{{Name: " ", Path: "/x"}} }, "identities: names must be non-empty"},
		{"identity path", func(s *Spec) { s.Identities = []Identity{{Name: "t", Path: "x"}} }, "identities['t'].path: must start with '/'"},
		{"identity placeholder", func(s *Spec) { s.Identities = []Identity{{Name: "t", Path: "/x/{mac}"}} }, "identities['t'].path: placeholders are not supported"},
		{"identity param name", func(s *Spec) {
			s.Identities = []Identity{{Name: "t", Path: "/x", Params: []IdentityParam{{Name: " "}}}}
		}, "identities['t'].params: names must be non-empty"},
		{"identity duplicate param", func(s *Spec) {
			s.Identities = []Identity{{Name: "t", Path: "/x", Params: []IdentityParam{{Name: "a"}, {Name: "a"}}}}
		}, "identities['t'].params['a']: duplicate parameter"},
		{"identity required default", func(s *Spec) {
			s.Identities = []Identity{{Name: "t", Path: "/x", Params: []IdentityParam{{Name: "a", Required: true, Default: str("1")}}}}
		}, "a required parameter cannot have a default"},
		{"api version without placeholder support", func(s *Spec) {
			s.Documents[0].Path = "/{api_version}/mac"
		}, "documents['mac'].path: uses {api_version} but the provider has no api_version"},
		{"api version in an identity of a provider without versions", func(s *Spec) {
			s.Identities = []Identity{{Name: "t", Path: "/{api_version}/t"}}
		}, "identities['t'].path: uses {api_version} but the provider has no api_version"},
		{"api version default", func(s *Spec) {
			s.APIVersion = &APIVersion{Default: "a/b", Versions: VersionList{Path: "/v", Format: ListLines}}
		}, "api_version.default: not a valid version, got 'a/b'"},
		{"api version listing path", func(s *Spec) {
			s.APIVersion = &APIVersion{Default: "v1", Versions: VersionList{Path: "v", Format: ListLines}}
		}, "api_version.versions.path: must start with '/'"},
		{"api version listing format", func(s *Spec) {
			s.APIVersion = &APIVersion{Default: "v1", Versions: VersionList{Path: "/v", Format: "xml"}}
		}, "api_version.versions.format: must be one of [lines json], got 'xml'"},
		{"api version json without field", func(s *Spec) {
			s.APIVersion = &APIVersion{Default: "v1", Versions: VersionList{Path: "/v", Format: ListJSON}}
		}, "api_version.versions.field: needed for json and only for json"},
		{"api version lines with field", func(s *Spec) {
			s.APIVersion = &APIVersion{Default: "v1", Versions: VersionList{Path: "/v", Format: ListLines, Field: str("x")}}
		}, "api_version.versions.field: needed for json and only for json"},
		{"api version as a param", func(s *Spec) {
			s.Documents[1].Path = "/{api_version}"
			s.Documents[1].Params = map[string]string{"api_version": "mac"}
			s.APIVersion = &APIVersion{Default: "v1", Versions: VersionList{Path: "/v", Format: ListLines}}
		}, "do not match params"},
		{"identity default not a choice", func(s *Spec) {
			s.Identities = []Identity{{Name: "t", Path: "/x", Params: []IdentityParam{{Name: "a", Default: str("z"), Choices: []string{"x", "y"}}}}}
		}, "identities['t'].params['a'].default: 'z' is not one of the choices"},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			s := valid()
			tc.mutate(s)
			err := s.Validate()
			if err == nil || !strings.Contains(err.Error(), tc.want) {
				t.Errorf("got %v, want an error containing %q", err, tc.want)
			}
		})
	}
}

func TestChainedParamsAndEscapedBracesAreValid(t *testing.T) {
	s := valid()
	s.Documents = []Document{
		{Name: "a", Path: "/a", Format: FormatText},
		{Name: "b", Path: "/b/{a}", Format: FormatText, Params: map[string]string{"a": "a"}},
		{Name: "c", Path: "/c/{b}/{{literal}}", Format: FormatJSON, Params: map[string]string{"b": "b"}},
	}
	s.Keys = map[string]KeyMapping{"hostname": {Document: "c"}}
	if err := s.Validate(); err != nil {
		t.Error(err)
	}
}

func TestPrimaryDocument(t *testing.T) {
	name, err := valid().PrimaryDocument()
	if err != nil || name != "mac" {
		t.Errorf("got %q, %v", name, err)
	}
	if _, err := (&Spec{Name: "empty"}).PrimaryDocument(); err == nil {
		t.Error("want an error for a provider with no documents")
	}
}

func TestKeyNamesStandardFirstThenSorted(t *testing.T) {
	s := &Spec{Keys: map[string]KeyMapping{
		"zeta": {}, "hostname": {}, "alpha": {}, "instance-id": {}, "ipv6": {},
	}}
	want := []string{"instance-id", "ipv6", "hostname", "alpha", "zeta"}
	if got := s.KeyNames(); !reflect.DeepEqual(got, want) {
		t.Errorf("got %v, want %v", got, want)
	}
}

func TestDocumentLookup(t *testing.T) {
	s := valid()
	if doc, ok := s.Document("nic"); !ok || doc.Format != FormatJSON {
		t.Errorf("got %+v, %v", doc, ok)
	}
	if _, ok := s.Document("nope"); ok {
		t.Error("found a document that does not exist")
	}
}

func TestRegistryGet(t *testing.T) {
	reg, err := NewRegistry(&Spec{Name: "a"}, &Spec{Name: "b"})
	if err != nil {
		t.Fatal(err)
	}
	if s, err := reg.Get("b"); err != nil || s.Name != "b" {
		t.Errorf("got %v, %v", s, err)
	}
	_, err = reg.Get("c")
	if !errs.Is(err, errs.ProviderNotDetected) || err.Error() != "unknown provider 'c' (registered: a, b)" {
		t.Errorf("got %v", err)
	}
	empty, _ := NewRegistry()
	if _, err := empty.Get("x"); err == nil || !strings.HasSuffix(err.Error(), "(registered: none)") {
		t.Errorf("got %v", err)
	}
}

func TestRegistryRejectsDuplicates(t *testing.T) {
	if _, err := NewRegistry(&Spec{Name: "a"}, &Spec{Name: "a"}); err == nil ||
		!strings.Contains(err.Error(), "'a' is already registered") {
		t.Errorf("got %v", err)
	}
}

func provider(extra string) fstest.MapFS {
	return fstest.MapFS{
		"index.json": {Data: []byte(`{"providers": ["a"]}`)},
		"a.json":     {Data: []byte(`{"name": "a"` + extra + `}`)},
	}
}

func TestLoadFS(t *testing.T) {
	reg, err := LoadFS(provider(`, "notes": ["free text"], "documents": [
		{"name": "d", "path": "/d", "format": "text"}], "keys": {"hostname": {"document": "d", "expression": null}}`))
	if err != nil {
		t.Fatal(err)
	}
	a, _ := reg.Get("a")
	if len(a.Documents) != 1 || a.Keys["hostname"].Expression != nil || a.Auth != nil {
		t.Errorf("got %+v", a)
	}
}

func TestLoadFSIdentities(t *testing.T) {
	reg, err := LoadFS(provider(`, "identities": [
		{"name": "token", "path": "/t?v=1", "params": [
			{"name": "aud", "required": true},
			{"name": "fmt", "default": "a", "choices": ["a", "b"]}]},
		{"name": "plain", "path": "/p"}]`))
	if err != nil {
		t.Fatal(err)
	}
	a, _ := reg.Get("a")
	want := []Identity{
		{Name: "token", Path: "/t?v=1", Params: []IdentityParam{
			{Name: "aud", Required: true},
			{Name: "fmt", Default: str("a"), Choices: []string{"a", "b"}},
		}},
		{Name: "plain", Path: "/p"},
	}
	if !reflect.DeepEqual(a.Identities, want) {
		t.Errorf("got %+v, want %+v", a.Identities, want)
	}
	if got := a.IdentityNames(); !reflect.DeepEqual(got, []string{"token", "plain"}) {
		t.Errorf("IdentityNames() = %v", got)
	}
	if _, ok := a.Identity("plain"); !ok {
		t.Error("Identity(plain) not found")
	}
	if _, ok := a.Identity("nope"); ok {
		t.Error("Identity(nope) found")
	}
}

func TestBuiltinIdentities(t *testing.T) {
	reg := mustBuiltins(t)
	want := map[string][]string{
		"google":    {"token"},
		"amazon":    {"document", "pkcs7", "signature", "rsa2048"},
		"microsoft": {"attested"},
		"oracle":    {},
		"alibaba":   {},
	}
	for name, names := range want {
		s, err := reg.Get(name)
		if err != nil {
			t.Fatal(err)
		}
		if got := s.IdentityNames(); !reflect.DeepEqual(got, names) {
			t.Errorf("%s: identities %v, want %v", name, got, names)
		}
	}
}

func TestLoadFSAPIVersion(t *testing.T) {
	reg, err := LoadFS(provider(`, "api_version": {"default": "2", "versions": {"path": "/v", "format": "json", "field": "all"}},
		"documents": [{"name": "d", "path": "/{api_version}/d?x={api_version}", "format": "text"}],
		"identities": [{"name": "i", "path": "/{api_version}/i"}]`))
	if err != nil {
		t.Fatal(err)
	}
	a, _ := reg.Get("a")
	want := &APIVersion{Default: "2", Versions: VersionList{Path: "/v", Format: ListJSON, Field: str("all")}}
	if !reflect.DeepEqual(a.APIVersion, want) {
		t.Errorf("got %+v, want %+v", a.APIVersion, want)
	}
	reg, err = LoadFS(provider(`, "api_version": {"default": "1", "versions": {"path": "/v"}}`))
	if err != nil {
		t.Fatal(err)
	}
	a, _ = reg.Get("a")
	if a.APIVersion.Versions.Format != ListLines || a.APIVersion.Versions.Field != nil {
		t.Errorf("the format defaults to lines: %+v", a.APIVersion)
	}
}

func TestBuiltinAPIVersions(t *testing.T) {
	reg := mustBuiltins(t)
	want := map[string]string{"google": "v1", "amazon": "latest", "microsoft": "2025-04-07", "oracle": "", "alibaba": ""}
	for name, def := range want {
		s, _ := reg.Get(name)
		switch {
		case def == "" && s.APIVersion != nil:
			t.Errorf("%s must have no API versions", name)
		case def != "" && (s.APIVersion == nil || s.APIVersion.Default != def):
			t.Errorf("%s: %+v, want default %s", name, s.APIVersion, def)
		}
	}
	amazon, _ := reg.Get("amazon")
	if amazon.Auth.Path != "/latest/api/token" {
		t.Errorf("the token path must not be versioned: %s", amazon.Auth.Path)
	}
}

func TestIsValidAPIVersion(t *testing.T) {
	for _, ok := range []string{"v1", "latest", "2025-04-07", "1.0", "a_b"} {
		if !IsValidAPIVersion(ok) {
			t.Errorf("%q must be valid", ok)
		}
	}
	for _, bad := range []string{"", "a/b", "a?b", "a&b", "a#b", "a%41", "a b", "a\n", "\u00e9", "../x"} {
		if IsValidAPIVersion(bad) {
			t.Errorf("%q must be invalid", bad)
		}
	}
}

func TestLoadFSErrors(t *testing.T) {
	cases := []struct {
		name string
		fsys fstest.MapFS
		want string
	}{
		{"no index", fstest.MapFS{}, "index.json: file not found"},
		{"index shape", fstest.MapFS{"index.json": {Data: []byte(`{"provider": []}`)}}, "index.json: invalid JSON"},
		{"index missing providers", fstest.MapFS{"index.json": {Data: []byte(`{}`)}}, "index.json: missing field 'providers'"},
		{"missing file", fstest.MapFS{"index.json": {Data: []byte(`{"providers": ["a"]}`)}}, "a.json: file not found"},
		{"bad json", fstest.MapFS{"index.json": {Data: []byte(`{"providers": ["a"]}`)}, "a.json": {Data: []byte(`{nope`)}}, "a.json: invalid JSON"},
		{"extra data", fstest.MapFS{"index.json": {Data: []byte(`{"providers": []} {}`)}}, "index.json: invalid JSON: extra data"},
		{"name mismatch", fstest.MapFS{"index.json": {Data: []byte(`{"providers": ["a"]}`)}, "a.json": {Data: []byte(`{"name": "b"}`)}}, "name 'b' does not match the file name"},
		{"missing name", fstest.MapFS{"index.json": {Data: []byte(`{"providers": ["a"]}`)}, "a.json": {Data: []byte(`{}`)}}, "a.json: name: missing field"},
		{"unknown field", provider(`, "nmae": 1`), "unknown field"},
		{"wrong type", provider(`, "dmi_match": "x"`), "a.json: invalid JSON"},
		{"probe without path", provider(`, "probes": [{}]`), "probes[0].path: missing field"},
		{"auth without method", provider(`, "auth": {"path": "/", "apply_header": "X"}`), "auth.method: missing field"},
		{"auth without path", provider(`, "auth": {"method": "PUT", "apply_header": "X"}`), "auth.path: missing field"},
		{"auth without header", provider(`, "auth": {"method": "PUT", "path": "/"}`), "auth.apply_header: missing field"},
		{"document without name", provider(`, "documents": [{"path": "/", "format": "text"}]`), "documents[0].name: missing field"},
		{"document without path", provider(`, "documents": [{"name": "d", "format": "text"}]`), "documents[0].path: missing field"},
		{"document without format", provider(`, "documents": [{"name": "d", "path": "/"}]`), "documents[0].format: missing field"},
		{"duplicate document", provider(`, "documents": [
			{"name": "d", "path": "/", "format": "text"}, {"name": "d", "path": "/", "format": "text"}]`), "documents[1].name: duplicate document 'd'"},
		{"api version without default", provider(`, "api_version": {"versions": {"path": "/"}}`), "api_version.default: missing field"},
		{"api version without versions", provider(`, "api_version": {"default": "1"}`), "api_version.versions: missing field"},
		{"api version without path", provider(`, "api_version": {"default": "1", "versions": {}}`), "api_version.versions.path: missing field"},
		{"api version unknown field", provider(`, "api_version": {"default": "1", "versions": {"path": "/", "x": 1}}`), "unknown field"},
		{"identity without name", provider(`, "identities": [{"path": "/"}]`), "identities[0].name: missing field"},
		{"identity without path", provider(`, "identities": [{"name": "t"}]`), "identities[0].path: missing field"},
		{"identity param without name", provider(`, "identities": [{"name": "t", "path": "/", "params": [{}]}]`), "identities[0].params[0].name: missing field"},
		{"identity required not a bool", provider(`, "identities": [{"name": "t", "path": "/", "params": [{"name": "a", "required": "y"}]}]`), "a.json: invalid JSON"},
		{"duplicate identity", provider(`, "identities": [{"name": "t", "path": "/"}, {"name": "t", "path": "/"}]`), "identities[1].name: duplicate identity 't'"},
		{"key without document", provider(`, "keys": {"hostname": {}}`), "keys['hostname'].document: missing field"},
		{"validation error names the file", provider(`, "base_urls": ["ftp://x"]`), "a.json: base_urls[0]: must be an http URL"},
		{"duplicate provider", fstest.MapFS{"index.json": {Data: []byte(`{"providers": ["a", "a"]}`)}, "a.json": {Data: []byte(`{"name": "a"}`)}}, "already registered"},
	}
	for _, tc := range cases {
		t.Run(tc.name, func(t *testing.T) {
			_, err := LoadFS(tc.fsys)
			if err == nil || !strings.Contains(err.Error(), tc.want) {
				t.Errorf("got %v, want an error containing %q", err, tc.want)
			}
		})
	}
}
