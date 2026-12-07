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
	"bytes"
	"embed"
	"encoding/json"
	"fmt"
	"io"
	"io/fs"
	"strings"

	"github.com/smarlowucf/cloud-metadata/go/internal/errs"
	"github.com/smarlowucf/cloud-metadata/go/internal/pycompat"
)

//go:embed data/*.json
var embedded embed.FS

const indexFile = "index.json"

// The file layout is described in the module docstring of
// src/cloud_metadata/providers/_loader.py. Required fields are pointers, so a
// missing field can be told from an empty one. Go matches field names without
// regard to case, which the Python loader does not; the Python tests keep the
// data files exact.

type fileIndex struct {
	Providers *[]string `json:"providers"`
}

type fileProbe struct {
	Path *string `json:"path"`
}

type fileAuth struct {
	Method         *string           `json:"method"`
	Path           *string           `json:"path"`
	ApplyHeader    *string           `json:"apply_header"`
	RequestHeaders map[string]string `json:"request_headers"`
}

type fileDocument struct {
	Name   *string           `json:"name"`
	Path   *string           `json:"path"`
	Format *string           `json:"format"`
	Params map[string]string `json:"params"`
}

type fileKey struct {
	Document   *string `json:"document"`
	Expression *string `json:"expression"`
}

type fileIdentityParam struct {
	Name     *string  `json:"name"`
	Required *bool    `json:"required"`
	Default  *string  `json:"default"`
	Choices  []string `json:"choices"`
}

type fileIdentity struct {
	Name   *string             `json:"name"`
	Path   *string             `json:"path"`
	Params []fileIdentityParam `json:"params"`
}

type fileVersionList struct {
	Path   *string `json:"path"`
	Format *string `json:"format"`
	Field  *string `json:"field"`
}

type fileAPIVersion struct {
	Default  *string          `json:"default"`
	Versions *fileVersionList `json:"versions"`
}

type fileSpec struct {
	Name           *string            `json:"name"`
	Notes          []string           `json:"notes"`
	DMIMatch       []string           `json:"dmi_match"`
	Probes         []fileProbe        `json:"probes"`
	BaseURLs       []string           `json:"base_urls"`
	RequestHeaders map[string]string  `json:"request_headers"`
	Auth           *fileAuth          `json:"auth"`
	Documents      []fileDocument     `json:"documents"`
	Keys           map[string]fileKey `json:"keys"`
	Identities     []fileIdentity     `json:"identities"`
	APIVersion     *fileAPIVersion    `json:"api_version"`
}

// Builtins returns the built-in providers in registry (and detection) order.
func Builtins() (*Registry, error) {
	sub, err := fs.Sub(embedded, "data")
	if err != nil {
		return nil, err
	}
	return LoadFS(sub)
}

// LoadFS reads index.json and the provider files it lists from fsys.
func LoadFS(fsys fs.FS) (*Registry, error) {
	var index fileIndex
	if err := decodeFile(fsys, indexFile, &index); err != nil {
		return nil, err
	}
	if index.Providers == nil {
		return nil, fmt.Errorf("%s: missing field 'providers'", indexFile)
	}
	specs := make([]*Spec, 0, len(*index.Providers))
	for _, name := range *index.Providers {
		filename := name + ".json"
		var file fileSpec
		if err := decodeFile(fsys, filename, &file); err != nil {
			return nil, err
		}
		spec, err := file.build(filename)
		if err != nil {
			return nil, err
		}
		if spec.Name != name {
			return nil, fmt.Errorf("%s: name %s does not match the file name", filename, pycompat.Repr(spec.Name))
		}
		specs = append(specs, spec)
	}
	return NewRegistry(specs...)
}

func decodeFile(fsys fs.FS, name string, into any) error {
	raw, err := fs.ReadFile(fsys, name)
	if err != nil {
		return fmt.Errorf("%s: file not found in the provider data directory", name)
	}
	dec := json.NewDecoder(bytes.NewReader(raw))
	dec.DisallowUnknownFields()
	if err := dec.Decode(into); err != nil {
		return fmt.Errorf("%s: invalid JSON: %v", name, err)
	}
	if _, err := dec.Token(); err != io.EOF {
		return fmt.Errorf("%s: invalid JSON: extra data after the value", name)
	}
	return nil
}

func required(value *string, where string) (string, error) {
	if value == nil {
		return "", fmt.Errorf("%s: missing field", where)
	}
	return *value, nil
}

func (f fileSpec) build(source string) (*Spec, error) {
	s, err := f.convert(source)
	if err != nil {
		return nil, err
	}
	if err := s.Validate(); err != nil {
		return nil, fmt.Errorf("%s: %v", source, err)
	}
	return s, nil
}

func (f fileSpec) convert(source string) (*Spec, error) {
	fail := func(err error) (*Spec, error) { return nil, fmt.Errorf("%s: %v", source, err) }
	name, err := required(f.Name, "name")
	if err != nil {
		return fail(err)
	}
	s := &Spec{
		Name:           name,
		DMIMatch:       f.DMIMatch,
		BaseURLs:       f.BaseURLs,
		RequestHeaders: orEmpty(f.RequestHeaders),
		Keys:           map[string]KeyMapping{},
	}
	for i, probe := range f.Probes {
		path, err := required(probe.Path, fmt.Sprintf("probes[%d].path", i))
		if err != nil {
			return fail(err)
		}
		s.Probes = append(s.Probes, Probe{Path: path})
	}
	if f.Auth != nil {
		if s.Auth, err = f.Auth.convert(); err != nil {
			return fail(err)
		}
	}
	seen := map[string]bool{}
	for i, doc := range f.Documents {
		where := fmt.Sprintf("documents[%d]", i)
		converted, err := doc.convert(where)
		if err != nil {
			return fail(err)
		}
		if seen[converted.Name] {
			return fail(fmt.Errorf("%s.name: duplicate document %s", where, pycompat.Repr(converted.Name)))
		}
		seen[converted.Name] = true
		s.Documents = append(s.Documents, converted)
	}
	for key, mapping := range f.Keys {
		document, err := required(mapping.Document, fmt.Sprintf("keys[%s].document", pycompat.Repr(key)))
		if err != nil {
			return fail(err)
		}
		s.Keys[key] = KeyMapping{Document: document, Expression: mapping.Expression}
	}
	seenIdentity := map[string]bool{}
	for i, identity := range f.Identities {
		where := fmt.Sprintf("identities[%d]", i)
		converted, err := identity.convert(where)
		if err != nil {
			return fail(err)
		}
		if seenIdentity[converted.Name] {
			return fail(fmt.Errorf("%s.name: duplicate identity %s", where, pycompat.Repr(converted.Name)))
		}
		seenIdentity[converted.Name] = true
		s.Identities = append(s.Identities, converted)
	}
	if f.APIVersion != nil {
		if s.APIVersion, err = f.APIVersion.convert("api_version"); err != nil {
			return fail(err)
		}
	}
	return s, nil
}

func (a fileAPIVersion) convert(where string) (*APIVersion, error) {
	def, err := required(a.Default, where+".default")
	if err != nil {
		return nil, err
	}
	if a.Versions == nil {
		return nil, fmt.Errorf("%s.versions: missing field", where)
	}
	path, err := required(a.Versions.Path, where+".versions.path")
	if err != nil {
		return nil, err
	}
	format := ListLines
	if a.Versions.Format != nil {
		format = *a.Versions.Format
	}
	return &APIVersion{Default: def, Versions: VersionList{Path: path, Format: format, Field: a.Versions.Field}}, nil
}

func (i fileIdentity) convert(where string) (Identity, error) {
	name, err := required(i.Name, where+".name")
	if err != nil {
		return Identity{}, err
	}
	path, err := required(i.Path, where+".path")
	if err != nil {
		return Identity{}, err
	}
	identity := Identity{Name: name, Path: path}
	for index, param := range i.Params {
		here := fmt.Sprintf("%s.params[%d]", where, index)
		paramName, err := required(param.Name, here+".name")
		if err != nil {
			return Identity{}, err
		}
		identity.Params = append(identity.Params, IdentityParam{
			Name:     paramName,
			Required: param.Required != nil && *param.Required,
			Default:  param.Default,
			Choices:  param.Choices,
		})
	}
	return identity, nil
}

func (a fileAuth) convert() (*Auth, error) {
	method, err := required(a.Method, "auth.method")
	if err != nil {
		return nil, err
	}
	path, err := required(a.Path, "auth.path")
	if err != nil {
		return nil, err
	}
	header, err := required(a.ApplyHeader, "auth.apply_header")
	if err != nil {
		return nil, err
	}
	return &Auth{Method: method, Path: path, ApplyHeader: header, RequestHeaders: orEmpty(a.RequestHeaders)}, nil
}

func (d fileDocument) convert(where string) (Document, error) {
	name, err := required(d.Name, where+".name")
	if err != nil {
		return Document{}, err
	}
	path, err := required(d.Path, where+".path")
	if err != nil {
		return Document{}, err
	}
	format, err := required(d.Format, where+".format")
	if err != nil {
		return Document{}, err
	}
	return Document{Name: name, Path: path, Format: format, Params: orEmpty(d.Params)}, nil
}

func orEmpty(m map[string]string) map[string]string {
	if m == nil {
		return map[string]string{}
	}
	return m
}

// Registry is an ordered set of providers. The CLI only uses the built-in
// providers, so there is no way to add one later.
type Registry struct {
	specs []*Spec
}

// NewRegistry returns a registry with the given providers, in order. It
// rejects a duplicate name.
func NewRegistry(specs ...*Spec) (*Registry, error) {
	seen := map[string]bool{}
	for _, s := range specs {
		if seen[s.Name] {
			return nil, fmt.Errorf("name: provider %s is already registered", pycompat.Repr(s.Name))
		}
		seen[s.Name] = true
	}
	return &Registry{specs: specs}, nil
}

// Specs returns the providers in registry order.
func (r *Registry) Specs() []*Spec { return r.specs }

// Names returns the provider names in registry order.
func (r *Registry) Names() []string {
	names := make([]string, len(r.specs))
	for i, s := range r.specs {
		names[i] = s.Name
	}
	return names
}

// Get returns the provider with the given name, or a ProviderNotDetected
// error that lists the known names.
func (r *Registry) Get(name string) (*Spec, error) {
	for _, s := range r.specs {
		if s.Name == name {
			return s, nil
		}
	}
	known := strings.Join(r.Names(), ", ")
	if known == "" {
		known = "none"
	}
	return nil, errs.New(errs.ProviderNotDetected, "unknown provider %s (registered: %s)", pycompat.Repr(name), known)
}
