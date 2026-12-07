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

// Package spec describes cloud providers: how to detect each one, how to
// reach its metadata service and how its documents map to the standard keys.
//
// The built-in providers are the JSON files in the data directory, which is a
// copy of src/cloud_metadata/providers/data in the Python package. Run
// go/scripts/sync-data.sh after changing the originals.
package spec

import (
	"fmt"
	"net/url"
	"sort"
	"strings"

	"github.com/smarlowucf/cloud-metadata/go/internal/pycompat"
)

// StandardKeys are the keys every provider can map, in the order that the
// keys command lists them.
var StandardKeys = []string{
	"instance-id",
	"instance-type",
	"region",
	"zone",
	"private-ipv4",
	"private-ipv6",
	"public-ipv4",
	"public-ipv6",
	"ipv6",
	"hostname",
	"image-id",
}

// Document formats.
const (
	FormatJSON = "json"
	FormatText = "text"
)

// Probe is a path that confirms a provider during detection.
type Probe struct {
	Path string
}

// Auth is a token flow: request a token, then send it on later requests.
type Auth struct {
	Method         string
	Path           string
	ApplyHeader    string
	RequestHeaders map[string]string
}

// Document is a named metadata document. A path can contain placeholders such
// as {mac}. Params maps each placeholder to the name of a text document whose
// body is put in its place.
type Document struct {
	Name   string
	Path   string
	Format string
	Params map[string]string
}

// IdentityParam is a query parameter that the caller can pass to an identity
// request. A parameter without a Default that is not Required is left out of the
// request unless the caller gives it a value. If Choices is not empty, only
// those values are accepted.
type IdentityParam struct {
	Name     string
	Required bool
	Default  *string
	Choices  []string
}

// Identity is a request for a signed proof of identity, such as a token. It is
// never cached. Path can already contain a query string, and Params are
// appended to it in order.
type Identity struct {
	Name   string
	Path   string
	Params []IdentityParam
}

// Version list formats.
const (
	ListLines = "lines"
	ListJSON  = "json"
)

// APIVersionPlaceholder is the name of the placeholder that a path uses for
// the API version.
const APIVersionPlaceholder = "api_version"

// VersionList says where a provider lists its API versions. A lines body has
// one version per line, and a trailing "/" is dropped. A json body is an object
// whose Field is a list of versions.
type VersionList struct {
	Path   string
	Format string
	Field  *string
}

// APIVersion describes the API versions of a provider. Paths of documents and
// identities use {api_version}, which is the version the caller asked for, or
// Default.
type APIVersion struct {
	Default  string
	Versions VersionList
}

// IsValidAPIVersion reports whether value is safe to put into a path or a
// query string: letters, digits and "._-" only.
func IsValidAPIVersion(value string) bool {
	if value == "" {
		return false
	}
	for i := 0; i < len(value); i++ {
		c := value[i]
		ok := c >= 'a' && c <= 'z' || c >= 'A' && c <= 'Z' || c >= '0' && c <= '9' ||
			c == '.' || c == '_' || c == '-'
		if !ok {
			return false
		}
	}
	return true
}

// KeyMapping says where a standard key comes from. A nil Expression means the
// whole document.
type KeyMapping struct {
	Document   string
	Expression *string
}

// Spec is everything the engine and detection need to know about a provider.
type Spec struct {
	Name           string
	DMIMatch       []string
	Probes         []Probe
	BaseURLs       []string
	RequestHeaders map[string]string
	Auth           *Auth
	// Documents are in definition order. The first one is the primary document.
	Documents []Document
	Keys      map[string]KeyMapping
	// Identities are in definition order. The first one is the default.
	Identities []Identity
	// APIVersion is nil for a provider that has no API versions.
	APIVersion *APIVersion
}

// Identity returns the identity with the given name.
func (s *Spec) Identity(name string) (Identity, bool) {
	for _, identity := range s.Identities {
		if identity.Name == name {
			return identity, true
		}
	}
	return Identity{}, false
}

// IdentityNames returns the names of the identities, in definition order.
func (s *Spec) IdentityNames() []string {
	names := make([]string, len(s.Identities))
	for i, identity := range s.Identities {
		names[i] = identity.Name
	}
	return names
}

// Document returns the document with the given name.
func (s *Spec) Document(name string) (Document, bool) {
	for _, doc := range s.Documents {
		if doc.Name == name {
			return doc, true
		}
	}
	return Document{}, false
}

// PrimaryDocument returns the name of the first document.
func (s *Spec) PrimaryDocument() (string, error) {
	if len(s.Documents) == 0 {
		return "", fmt.Errorf("%s: the provider defines no documents", s.Name)
	}
	return s.Documents[0].Name, nil
}

// KeyNames returns the keys the provider maps: the standard keys first, in
// StandardKeys order, then any others sorted by name.
func (s *Spec) KeyNames() []string {
	var names, others []string
	for _, key := range StandardKeys {
		if _, ok := s.Keys[key]; ok {
			names = append(names, key)
		}
	}
	for key := range s.Keys {
		if !contains(StandardKeys, key) {
			others = append(others, key)
		}
	}
	sort.Strings(others)
	return append(names, others...)
}

func contains(list []string, value string) bool {
	for _, item := range list {
		if item == value {
			return true
		}
	}
	return false
}

var (
	authMethods     = []string{"GET", "POST", "PUT"}
	documentFormats = []string{FormatJSON, FormatText}
)

// Validate checks the spec. Errors name the bad field the way the Python
// ProviderSpec does.
func (s *Spec) Validate() error {
	for _, check := range []func() error{
		s.checkName, s.checkBaseURLs, s.checkProbes, s.checkAuth,
		s.checkDocuments, s.checkKeys, s.checkIdentities, s.checkAPIVersion,
	} {
		if err := check(); err != nil {
			return err
		}
	}
	return nil
}

func (s *Spec) checkName() error {
	if pycompat.Strip(s.Name) == "" {
		return fmt.Errorf("name: must be a non-empty string")
	}
	return nil
}

func (s *Spec) checkBaseURLs() error {
	for i, raw := range s.BaseURLs {
		u, err := url.Parse(raw)
		if err != nil || u.Scheme != "http" || u.Host == "" {
			return fmt.Errorf("base_urls[%d]: must be an http URL, got %s", i, pycompat.Repr(raw))
		}
	}
	return nil
}

func checkPath(field, path string) error {
	if !strings.HasPrefix(path, "/") {
		return fmt.Errorf("%s: must start with '/', got %s", field, pycompat.Repr(path))
	}
	return nil
}

func (s *Spec) checkProbes() error {
	for i, probe := range s.Probes {
		if err := checkPath(fmt.Sprintf("probes[%d].path", i), probe.Path); err != nil {
			return err
		}
	}
	return nil
}

func (s *Spec) checkAuth() error {
	auth := s.Auth
	if auth == nil {
		return nil
	}
	if !contains(authMethods, auth.Method) {
		return fmt.Errorf("auth.method: must be one of %v, got %s", authMethods, pycompat.Repr(auth.Method))
	}
	if err := checkPath("auth.path", auth.Path); err != nil {
		return err
	}
	if pycompat.Strip(auth.ApplyHeader) == "" {
		return fmt.Errorf("auth.apply_header: must be a non-empty header name")
	}
	return nil
}

func (s *Spec) checkDocuments() error {
	for _, doc := range s.Documents {
		where := "documents[" + pycompat.Repr(doc.Name) + "]"
		if !contains(documentFormats, doc.Format) {
			return fmt.Errorf("%s.format: must be one of %v, got %s", where, documentFormats, pycompat.Repr(doc.Format))
		}
		if err := checkPath(where+".path", doc.Path); err != nil {
			return err
		}
		if err := s.checkParams(where, doc); err != nil {
			return err
		}
	}
	return s.checkParamCycles()
}

func (s *Spec) checkParams(where string, doc Document) error {
	names, err := pycompat.Placeholders(doc.Path)
	if err != nil {
		return fmt.Errorf("%s.path: %v", where, err)
	}
	placeholders := map[string]bool{}
	for _, name := range names {
		if name != APIVersionPlaceholder {
			placeholders[name] = true
		}
	}
	if !sameKeys(placeholders, doc.Params) {
		return fmt.Errorf("%s.params: placeholders %s in the path do not match params %s",
			where, reprList(sortedKeys(placeholders)), reprList(sortedKeys(doc.Params)))
	}
	for _, param := range sortedKeys(doc.Params) {
		target := doc.Params[param]
		here := fmt.Sprintf("%s.params[%s]", where, pycompat.Repr(param))
		referenced, ok := s.Document(target)
		if !ok {
			return fmt.Errorf("%s: unknown document %s", here, pycompat.Repr(target))
		}
		if referenced.Format != FormatText {
			return fmt.Errorf("%s: document %s must be a text document", here, pycompat.Repr(target))
		}
	}
	return nil
}

func (s *Spec) checkParamCycles() error {
	for _, start := range s.Documents {
		seen := map[string]bool{}
		pending := []string{start.Name}
		for len(pending) > 0 {
			current := pending[len(pending)-1]
			pending = pending[:len(pending)-1]
			doc, _ := s.Document(current)
			for _, target := range doc.Params {
				if target == start.Name {
					return fmt.Errorf("documents[%s].params: depends on itself", pycompat.Repr(start.Name))
				}
				if !seen[target] {
					seen[target] = true
					pending = append(pending, target)
				}
			}
		}
	}
	return nil
}

func (s *Spec) checkKeys() error {
	for _, key := range sortedKeys(s.Keys) {
		mapping := s.Keys[key]
		if _, ok := s.Document(mapping.Document); !ok {
			return fmt.Errorf("keys[%s]: unknown document %s", pycompat.Repr(key), pycompat.Repr(mapping.Document))
		}
	}
	return nil
}

func (s *Spec) checkIdentities() error {
	for _, identity := range s.Identities {
		where := "identities[" + pycompat.Repr(identity.Name) + "]"
		if pycompat.Strip(identity.Name) == "" {
			return fmt.Errorf("identities: names must be non-empty")
		}
		if err := checkPath(where+".path", identity.Path); err != nil {
			return err
		}
		plain := strings.ReplaceAll(identity.Path, "{"+APIVersionPlaceholder+"}", "")
		if strings.ContainsAny(plain, "{}") {
			return fmt.Errorf("%s.path: placeholders are not supported", where)
		}
		if err := checkIdentityParams(where, identity); err != nil {
			return err
		}
	}
	return nil
}

func usesAPIVersion(path string) bool {
	names, _ := pycompat.Placeholders(path)
	return contains(names, APIVersionPlaceholder)
}

func (s *Spec) checkAPIVersion() error {
	var versioned []string
	for _, doc := range s.Documents {
		if usesAPIVersion(doc.Path) {
			versioned = append(versioned, "documents["+pycompat.Repr(doc.Name)+"]")
		}
	}
	for _, identity := range s.Identities {
		if usesAPIVersion(identity.Path) {
			versioned = append(versioned, "identities["+pycompat.Repr(identity.Name)+"]")
		}
	}
	api := s.APIVersion
	if api == nil {
		if len(versioned) > 0 {
			return fmt.Errorf("%s.path: uses {%s} but the provider has no api_version",
				versioned[0], APIVersionPlaceholder)
		}
		return nil
	}
	if !IsValidAPIVersion(api.Default) {
		return fmt.Errorf("api_version.default: not a valid version, got %s", pycompat.Repr(api.Default))
	}
	list := api.Versions
	if err := checkPath("api_version.versions.path", list.Path); err != nil {
		return err
	}
	if !contains([]string{ListLines, ListJSON}, list.Format) {
		return fmt.Errorf("api_version.versions.format: must be one of [lines json], got %s", pycompat.Repr(list.Format))
	}
	if (list.Format == ListJSON) != (list.Field != nil) {
		return fmt.Errorf("api_version.versions.field: needed for json and only for json")
	}
	return nil
}

func checkIdentityParams(where string, identity Identity) error {
	seen := map[string]bool{}
	for _, param := range identity.Params {
		here := fmt.Sprintf("%s.params[%s]", where, pycompat.Repr(param.Name))
		if pycompat.Strip(param.Name) == "" {
			return fmt.Errorf("%s.params: names must be non-empty", where)
		}
		if seen[param.Name] {
			return fmt.Errorf("%s: duplicate parameter", here)
		}
		seen[param.Name] = true
		if param.Required && param.Default != nil {
			return fmt.Errorf("%s: a required parameter cannot have a default", here)
		}
		if param.Default != nil && len(param.Choices) > 0 && !contains(param.Choices, *param.Default) {
			return fmt.Errorf("%s.default: %s is not one of the choices", here, pycompat.Repr(*param.Default))
		}
	}
	return nil
}

func sortedKeys[V any](m map[string]V) []string {
	keys := make([]string, 0, len(m))
	for key := range m {
		keys = append(keys, key)
	}
	sort.Strings(keys)
	return keys
}

func sameKeys[A, B any](a map[string]A, b map[string]B) bool {
	if len(a) != len(b) {
		return false
	}
	for key := range a {
		if _, ok := b[key]; !ok {
			return false
		}
	}
	return true
}

func reprList(items []string) string {
	quoted := make([]string, len(items))
	for i, item := range items {
		quoted[i] = pycompat.Repr(item)
	}
	return "[" + strings.Join(quoted, ", ") + "]"
}
