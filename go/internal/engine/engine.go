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

// Package engine fetches metadata documents and resolves standard keys for a
// provider. It is the port of src/cloud_metadata/engine.py.
//
// An Engine remembers what it learned in one run: which base URL answers, the
// session token and the documents it fetched. It is not safe for concurrent
// use.
package engine

import (
	"fmt"
	"io"
	"sort"
	"strings"
	"time"

	"github.com/smarlowucf/cloud-metadata/go/internal/errs"
	"github.com/smarlowucf/cloud-metadata/go/internal/functions"
	"github.com/smarlowucf/cloud-metadata/go/internal/httpx"
	"github.com/smarlowucf/cloud-metadata/go/internal/pycompat"
	"github.com/smarlowucf/cloud-metadata/go/internal/spec"
)

// HTTP statuses that the token flow looks at.
const (
	statusUnauthorized = 401
	statusNotFound     = 404
)

// A token request that times out, followed by one of these answers to the plain
// request, points at an AWS hop limit that is too low.
var hopLimitStatuses = []int{401, 403}

// HopLimitHint explains a likely AWS hop limit failure.
const HopLimitHint = "the token request timed out and the plain request was rejected; " +
	"if this runs in a container on AWS, the IMDS hop limit (HttpPutResponseHopLimit) " +
	"may be too low, so raise it to 2 or allow IMDSv1"

// Logger receives warnings.
type Logger interface {
	Warnf(format string, args ...any)
}

type writerLogger struct{ w io.Writer }

func (l writerLogger) Warnf(format string, args ...any) {
	fmt.Fprintf(l.w, format+"\n", args...)
}

// NewLogger returns a Logger that writes each warning as a line to w. Python's
// logging does the same by default: the bare message on stderr.
func NewLogger(w io.Writer) Logger { return writerLogger{w} }

type documentKey struct{ provider, name, version string }

type document struct {
	format string
	body   string
	value  any
	orders pycompat.Orders
}

// Engine talks to metadata services.
type Engine struct {
	http *httpx.Client
	log  Logger

	// APIVersion is the API version to use. Nil means the default of each
	// provider. It is an error to set it for a provider with no API versions.
	APIVersion *string

	workingBaseURL map[string]string
	// A token of "" is a token flow that failed, so plain requests are used.
	tokens      map[string]string
	hasToken    map[string]bool
	tokenErrors map[string]error
	documents   map[documentKey]*document
}

// New returns an Engine that sends requests with client.
func New(client *httpx.Client, log Logger) *Engine {
	return &Engine{
		http:           client,
		log:            log,
		workingBaseURL: map[string]string{},
		tokens:         map[string]string{},
		hasToken:       map[string]bool{},
		tokenErrors:    map[string]error{},
		documents:      map[documentKey]*document{},
	}
}

func (e *Engine) orderedBaseURLs(s *spec.Spec) []string {
	urls := append([]string(nil), s.BaseURLs...)
	last, ok := e.workingBaseURL[s.Name]
	if !ok {
		return urls
	}
	for i, url := range urls {
		if url == last {
			return append([]string{last}, append(urls[:i:i], urls[i+1:]...)...)
		}
	}
	return urls
}

// version returns the API version to use for a provider. has is false for a
// provider that has no API versions.
func (e *Engine) version(s *spec.Spec) (version string, has bool, err error) {
	if s.APIVersion == nil {
		if e.APIVersion != nil {
			return "", false, errs.New(errs.Usage, "%s: the provider has no API versions", s.Name)
		}
		return "", false, nil
	}
	if e.APIVersion == nil {
		return s.APIVersion.Default, true, nil
	}
	if !spec.IsValidAPIVersion(*e.APIVersion) {
		return "", false, errs.New(errs.Usage,
			"invalid API version %s: use only letters, digits, '.', '_' and '-'", pycompat.Repr(*e.APIVersion))
	}
	return *e.APIVersion, true, nil
}

// fillVersion puts the API version into a path that has the placeholder.
func fillVersion(path, version string, has bool) string {
	if !has {
		return path
	}
	return strings.ReplaceAll(path, "{"+spec.APIVersionPlaceholder+"}", version)
}

func isUnavailable(err error) bool { return errs.Is(err, errs.MetadataUnavailable) }

// send sends a request to the first base URL that answers.
//
// Only connection-level failures move on to the next base URL. If a service
// answers with an HTTP error, that error is returned straight away, because the
// other base URLs lead to the same service.
func (e *Engine) send(
	s *spec.Spec, method, path string, headers map[string]string, timeout time.Duration,
) (httpx.Response, error) {
	urls := e.orderedBaseURLs(s)
	if len(urls) == 0 {
		return httpx.Response{}, errs.Unavailable(0, nil, "%s: no base_urls to query", s.Name)
	}
	var lastError error
	for _, baseURL := range urls {
		full, err := httpx.JoinURL(baseURL, path)
		if err != nil {
			return httpx.Response{}, err
		}
		response, err := e.http.Do(method, full, headers, timeout)
		if err != nil {
			if isUnavailable(err) && errs.StatusOf(err) == 0 {
				lastError = err
				continue
			}
			return httpx.Response{}, err
		}
		e.workingBaseURL[s.Name] = baseURL
		return response, nil
	}
	return httpx.Response{}, errs.Unavailable(0, lastError,
		"%s: no metadata service reachable (%v)", s.Name, lastError)
}

func merged(maps ...map[string]string) map[string]string {
	out := map[string]string{}
	for _, m := range maps {
		for key, value := range m {
			out[key] = value
		}
	}
	return out
}

// fetchToken runs the token flow. ok is false if no token could be obtained.
func (e *Engine) fetchToken(
	s *spec.Spec, timeout time.Duration,
) (token string, ok bool, err error) {
	headers := merged(s.RequestHeaders, s.Auth.RequestHeaders)
	response, err := e.send(s, s.Auth.Method, s.Auth.Path, headers, timeout)
	if err != nil {
		if !isUnavailable(err) {
			return "", false, err
		}
		e.log.Warnf("%s: token request failed (%v)", s.Name, err)
		e.tokenErrors[s.Name] = err
		return "", false, nil
	}
	token = pycompat.Strip(response.Body)
	return token, token != "", nil
}

func (e *Engine) sessionToken(s *spec.Spec, timeout time.Duration) (string, bool, error) {
	if s.Auth == nil {
		return "", false, nil
	}
	if !e.hasToken[s.Name] {
		token, ok, err := e.fetchToken(s, timeout)
		if err != nil {
			return "", false, err
		}
		if !ok {
			token = ""
		}
		e.tokens[s.Name], e.hasToken[s.Name] = token, true
	}
	token := e.tokens[s.Name]
	return token, token != "", nil
}

// sendWithoutToken sends a plain request, explaining a likely AWS hop limit
// failure.
func (e *Engine) sendWithoutToken(
	s *spec.Spec, method, path string, headers map[string]string, timeout time.Duration,
) (httpx.Response, error) {
	response, err := e.send(s, method, path, headers, timeout)
	if err == nil || !isUnavailable(err) {
		return response, err
	}
	status := errs.StatusOf(err)
	if httpx.IsTimeout(e.tokenErrors[s.Name]) && containsInt(hopLimitStatuses, status) {
		return response, errs.Unavailable(status, err, "%s: %v; %s", s.Name, err, HopLimitHint)
	}
	return response, err
}

func containsInt(list []int, value int) bool {
	for _, item := range list {
		if item == value {
			return true
		}
	}
	return false
}

// Request sends one request to the provider, applying its headers and token
// flow.
//
// If the provider has an auth flow, a token is requested first and sent in
// ApplyHeader. A token that the service rejects with 401 is replaced once. If
// no token can be obtained, the request is sent without one (for example AWS
// IMDSv1).
func (e *Engine) Request(
	s *spec.Spec, method, path string, timeout time.Duration,
) (httpx.Response, error) {
	token, ok, err := e.sessionToken(s, timeout)
	if err != nil {
		return httpx.Response{}, err
	}
	if !ok {
		return e.sendWithoutToken(s, method, path, merged(s.RequestHeaders), timeout)
	}
	headers := merged(s.RequestHeaders)
	headers[s.Auth.ApplyHeader] = token
	response, err := e.send(s, method, path, headers, timeout)
	if err == nil || !isUnavailable(err) || errs.StatusOf(err) != statusUnauthorized {
		return response, err
	}
	// The token expired or was revoked: get a new one and try once more.
	delete(e.hasToken, s.Name)
	delete(e.tokens, s.Name)
	token, ok, err = e.sessionToken(s, timeout)
	if err != nil {
		return httpx.Response{}, err
	}
	if !ok {
		return e.sendWithoutToken(s, method, path, merged(s.RequestHeaders), timeout)
	}
	headers[s.Auth.ApplyHeader] = token
	return e.send(s, method, path, headers, timeout)
}

func unknownDocument(name string) error {
	return errs.New(errs.Usage, "unknown document %s", pycompat.Repr(name))
}

// resolvePath fills the placeholders of a document path from other documents.
func (e *Engine) resolvePath(
	s *spec.Spec, doc spec.Document, timeout time.Duration, version string, hasVersion bool,
) (string, error) {
	params := make([]string, 0, len(doc.Params))
	for param := range doc.Params {
		params = append(params, param)
	}
	sort.Strings(params)
	values := map[string]string{}
	for _, param := range params {
		fetched, err := e.document(s, doc.Params[param], timeout)
		if err != nil {
			return "", err
		}
		// A value from the service must not be able to change the path.
		values[param] = pycompat.QuotePath(fetched.value.(string))
	}
	path, err := pycompat.Format(fillVersion(doc.Path, version, hasVersion), values)
	if err != nil {
		return "", errs.New(errs.Usage, "%s: document %s: %v", s.Name, pycompat.Repr(doc.Name), err)
	}
	return path, nil
}

func (e *Engine) parse(s *spec.Spec, doc spec.Document, body string) (*document, error) {
	if doc.Format == spec.FormatText {
		return &document{format: doc.Format, body: body, value: pycompat.Strip(body)}, nil
	}
	value, orders, err := pycompat.DecodeJSON(body)
	if err != nil {
		return nil, errs.Unavailable(0, err, "%s: document %s is not valid JSON: %v",
			s.Name, pycompat.Repr(doc.Name), err)
	}
	return &document{format: doc.Format, body: body, value: value, orders: orders}, nil
}

// document returns a document, fetching it only the first time.
func (e *Engine) document(s *spec.Spec, name string, timeout time.Duration) (*document, error) {
	version, hasVersion, err := e.version(s)
	if err != nil {
		return nil, err
	}
	doc, ok := s.Document(name)
	if !ok {
		return nil, unknownDocument(name)
	}
	key := documentKey{s.Name, name, version}
	if cached, ok := e.documents[key]; ok {
		return cached, nil
	}
	path, err := e.resolvePath(s, doc, timeout, version, hasVersion)
	if err != nil {
		return nil, err
	}
	response, err := e.Request(s, "GET", path, timeout)
	if err != nil {
		return nil, err
	}
	fetched, err := e.parse(s, doc, response.Body)
	if err != nil {
		return nil, err
	}
	e.documents[key] = fetched
	return fetched, nil
}

// Result is the value of an expression, with what is needed to write it the
// way Python does.
type Result struct {
	Value  any
	orders pycompat.Orders
}

// String returns the value if it is a string.
func (r Result) String() (string, bool) {
	text, ok := r.Value.(string)
	return text, ok
}

// JSON writes the value as JSON: compact, or indented by two spaces.
func (r Result) JSON(indent bool) (string, error) {
	return pycompat.EncodeWith(r.Value, r.orders, indent)
}

func (e *Engine) documentName(s *spec.Spec, name *string) (string, error) {
	if name != nil {
		return *name, nil
	}
	primary, err := s.PrimaryDocument()
	if err != nil {
		return "", errs.New(errs.Usage, "%v", err)
	}
	return primary, nil
}

// Evaluate evaluates a JMESPath expression against a document. A nil document
// is the primary document, and a nil expression returns the whole document.
func (e *Engine) Evaluate(
	s *spec.Spec, expression, documentName *string, timeout time.Duration,
) (Result, error) {
	name, err := e.documentName(s, documentName)
	if err != nil {
		return Result{}, err
	}
	fetched, err := e.document(s, name, timeout)
	if err != nil {
		return Result{}, err
	}
	if expression == nil {
		return Result{fetched.value, fetched.orders}, nil
	}
	value, err := functions.Search(*expression, fetched.value, fetched.orders)
	if err != nil {
		return Result{}, err
	}
	return Result{value, fetched.orders}, nil
}

// Raw returns a document as the service sent it: a string for a text document,
// and for a JSON document its objects in the order of the service and its
// numbers as written. Encode it with pycompat.Encode.
func (e *Engine) Raw(s *spec.Spec, documentName *string, timeout time.Duration) (any, error) {
	name, err := e.documentName(s, documentName)
	if err != nil {
		return nil, err
	}
	fetched, err := e.document(s, name, timeout)
	if err != nil {
		return nil, err
	}
	if fetched.format == spec.FormatText {
		return fetched.value, nil
	}
	return pycompat.DecodeOrdered(fetched.body)
}

func isEmpty(value any) bool {
	switch v := value.(type) {
	case nil:
		return true
	case string:
		return v == ""
	case []any:
		return len(v) == 0
	case map[string]any:
		return len(v) == 0
	}
	return false
}

// Resolve returns the value of a standard key as a string. Strings are
// returned as they are and other values as compact JSON.
//
// It returns a KeyNotAvailable error if the provider does not map the key, the
// value is empty, or the service has no such document (HTTP 404), and a
// MetadataUnavailable error if the service cannot be reached or fails.
func (e *Engine) Resolve(s *spec.Spec, key string, timeout time.Duration) (string, error) {
	mapping, ok := s.Keys[key]
	if !ok {
		return "", errs.New(errs.KeyNotAvailable, "%s: key %s is not available", s.Name, pycompat.Repr(key))
	}
	noValue := func(cause error) error {
		err := errs.New(errs.KeyNotAvailable, "%s: key %s has no value on this instance",
			s.Name, pycompat.Repr(key))
		err.Cause = cause
		return err
	}
	result, err := e.Evaluate(s, mapping.Expression, &mapping.Document, timeout)
	if err != nil {
		if isUnavailable(err) && errs.StatusOf(err) == statusNotFound {
			return "", noValue(err)
		}
		return "", err
	}
	value := result.Value
	if text, ok := value.(string); ok {
		value = pycompat.Strip(text)
	}
	if isEmpty(value) {
		return "", noValue(nil)
	}
	if text, ok := value.(string); ok {
		return text, nil
	}
	return pycompat.EncodeWith(value, result.orders, false)
}

// Param is one request parameter of an identity, as the caller gave it.
type Param struct{ Name, Value string }

func invalidIdentity(format string, args ...any) error {
	return errs.New(errs.Usage, format, args...)
}

// identityQuery checks the caller's parameters and returns the query pairs in
// the order the identity declares them.
func identityQuery(name string, identity spec.Identity, params []Param) ([]Param, error) {
	known := make([]string, len(identity.Params))
	for i, param := range identity.Params {
		known[i] = param.Name
	}
	sort.Strings(known)
	given := map[string]string{}
	for _, param := range params {
		if !containsString(known, param.Name) {
			msg := fmt.Sprintf("identity %s has no parameter %s", pycompat.Repr(name), pycompat.Repr(param.Name))
			if len(known) > 0 {
				msg += " (available: " + strings.Join(known, ", ") + ")"
			}
			return nil, invalidIdentity("%s", msg)
		}
		given[param.Name] = param.Value
	}
	var pairs []Param
	for _, param := range identity.Params {
		value, ok := given[param.Name]
		if !ok && param.Default != nil {
			value, ok = *param.Default, true
		}
		if !ok {
			if param.Required {
				return nil, invalidIdentity("identity %s needs the parameter %s",
					pycompat.Repr(name), pycompat.Repr(param.Name))
			}
			continue
		}
		if value == "" {
			return nil, invalidIdentity("identity %s: parameter %s must not be empty",
				pycompat.Repr(name), pycompat.Repr(param.Name))
		}
		if len(param.Choices) > 0 && !containsString(param.Choices, value) {
			return nil, invalidIdentity("identity %s: parameter %s must be one of %s, got %s",
				pycompat.Repr(name), pycompat.Repr(param.Name), strings.Join(param.Choices, ", "), pycompat.Repr(value))
		}
		pairs = append(pairs, Param{param.Name, value})
	}
	return pairs, nil
}

func containsString(list []string, value string) bool {
	for _, item := range list {
		if item == value {
			return true
		}
	}
	return false
}

// FetchIdentity requests a proof of identity and returns the stripped response
// body. The answer is never cached, because it depends on the parameters and on
// the time of the request. Parameter values are percent-encoded.
//
// It returns a KeyNotAvailable error if the provider has no identities, or the
// service has none for this instance (HTTP 404) or answers with nothing, a
// Usage error if the name or a parameter is not valid, and a
// MetadataUnavailable error if the service cannot be reached or fails.
func (e *Engine) FetchIdentity(
	s *spec.Spec, name string, params []Param, timeout time.Duration,
) (string, error) {
	if len(s.Identities) == 0 {
		return "", errs.New(errs.KeyNotAvailable, "%s: the provider does not offer an identity", s.Name)
	}
	identity, ok := s.Identity(name)
	if !ok {
		return "", invalidIdentity("%s: unknown identity %s (available: %s)",
			s.Name, pycompat.Repr(name), strings.Join(s.IdentityNames(), ", "))
	}
	pairs, err := identityQuery(name, identity, params)
	if err != nil {
		return "", err
	}
	version, hasVersion, err := e.version(s)
	if err != nil {
		return "", err
	}
	path := fillVersion(identity.Path, version, hasVersion)
	if len(pairs) > 0 {
		separator := "?"
		if strings.Contains(path, "?") {
			separator = "&"
		}
		encoded := make([]string, len(pairs))
		for i, pair := range pairs {
			encoded[i] = pycompat.QuoteQuery(pair.Name) + "=" + pycompat.QuoteQuery(pair.Value)
		}
		path += separator + strings.Join(encoded, "&")
	}
	response, err := e.Request(s, "GET", path, timeout)
	if err != nil {
		if isUnavailable(err) && errs.StatusOf(err) == statusNotFound {
			notFound := errs.New(errs.KeyNotAvailable, "%s: identity %s is not available on this instance",
				s.Name, pycompat.Repr(name))
			notFound.Cause = err
			return "", notFound
		}
		return "", err
	}
	body := pycompat.Strip(response.Body)
	if body == "" {
		return "", errs.New(errs.KeyNotAvailable, "%s: identity %s returned nothing", s.Name, pycompat.Repr(name))
	}
	return body, nil
}

// checkPath accepts only a path that cannot break the request line: it starts
// with "/" and has only printable ASCII characters and no spaces.
func checkPath(path string) error {
	printable := true
	for _, r := range path {
		if r < 0x21 || r > 0x7e {
			printable = false
		}
	}
	if !strings.HasPrefix(path, "/") || !printable {
		return errs.New(errs.Usage,
			"the path must start with '/' and have only printable ASCII characters and no spaces, got %s",
			pycompat.Repr(path))
	}
	return nil
}

// Fetch requests one path of the metadata service and returns the stripped
// body. The path is sent as it is, after the base URL, with the provider's
// headers and token flow. It can have a query string. The answer is never
// cached and can be empty.
//
// It returns a Usage error if the path is not valid, a KeyNotAvailable error if
// the service has nothing at the path (HTTP 404), and a MetadataUnavailable
// error if the service cannot be reached or fails.
func (e *Engine) Fetch(s *spec.Spec, path string, timeout time.Duration) (string, error) {
	if err := checkPath(path); err != nil {
		return "", err
	}
	response, err := e.Request(s, "GET", path, timeout)
	if err != nil {
		if isUnavailable(err) && errs.StatusOf(err) == statusNotFound {
			notFound := errs.New(errs.KeyNotAvailable, "%s: nothing at %s (HTTP 404)", s.Name, pycompat.Repr(path))
			notFound.Cause = err
			return "", notFound
		}
		return "", err
	}
	return pycompat.Strip(response.Body), nil
}

// APIVersions returns the API versions that the service lists, in its order.
//
// It returns a KeyNotAvailable error if the provider has no API versions or the
// service has no listing (HTTP 404), and a MetadataUnavailable error if the
// service cannot be reached, fails or sends a list that cannot be read.
func (e *Engine) APIVersions(s *spec.Spec, timeout time.Duration) ([]string, error) {
	api := s.APIVersion
	if api == nil {
		return nil, errs.New(errs.KeyNotAvailable, "%s: the provider has no API versions", s.Name)
	}
	list := api.Versions
	response, err := e.Request(s, "GET", list.Path, timeout)
	if err != nil {
		if isUnavailable(err) && errs.StatusOf(err) == statusNotFound {
			notFound := errs.New(errs.KeyNotAvailable, "%s: the service lists no API versions (HTTP 404)", s.Name)
			notFound.Cause = err
			return nil, notFound
		}
		return nil, err
	}
	if list.Format == spec.ListLines {
		versions := []string{}
		for _, line := range strings.Split(response.Body, "\n") {
			if line = strings.TrimRight(pycompat.Strip(line), "/"); line != "" {
				versions = append(versions, line)
			}
		}
		return versions, nil
	}
	parsed, err := e.parse(s, spec.Document{Name: "api versions", Path: list.Path, Format: spec.FormatJSON}, response.Body)
	if err != nil {
		return nil, err
	}
	noList := func() error {
		return errs.Unavailable(0, nil, "%s: the API version list has no %s list", s.Name, pycompat.Repr(*list.Field))
	}
	object, ok := parsed.value.(map[string]any)
	if !ok {
		return nil, noList()
	}
	items, ok := object[*list.Field].([]any)
	if !ok {
		return nil, noList()
	}
	versions := make([]string, len(items))
	for i, item := range items {
		if versions[i], ok = item.(string); !ok {
			return nil, noList()
		}
	}
	return versions, nil
}
