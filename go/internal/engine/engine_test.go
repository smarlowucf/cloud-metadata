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

package engine

import (
	"errors"
	"fmt"
	"net/http"
	"strings"
	"sync"
	"testing"
	"time"

	"github.com/smarlowucf/cloud-metadata/go/internal/errs"
	"github.com/smarlowucf/cloud-metadata/go/internal/httpx"
	"github.com/smarlowucf/cloud-metadata/go/internal/nettest"
	"github.com/smarlowucf/cloud-metadata/go/internal/pycompat"
	"github.com/smarlowucf/cloud-metadata/go/internal/spec"
)

const timeout = time.Second

func ptr(s string) *string { return &s }

// recorder remembers the requests that a fake service saw.
type recorder struct {
	mu       sync.Mutex
	requests []string
	headers  []http.Header
}

func (r *recorder) add(req *http.Request) {
	r.mu.Lock()
	defer r.mu.Unlock()
	r.requests = append(r.requests, req.Method+" "+req.URL.RequestURI())
	r.headers = append(r.headers, req.Header.Clone())
}

func (r *recorder) all() []string {
	r.mu.Lock()
	defer r.mu.Unlock()
	return append([]string(nil), r.requests...)
}

func (r *recorder) count(prefix string) int {
	n := 0
	for _, request := range r.all() {
		if strings.HasPrefix(request, prefix) {
			n++
		}
	}
	return n
}

// header returns a header of the i-th request.
func (r *recorder) header(i int, name string) string {
	r.mu.Lock()
	defer r.mu.Unlock()
	return r.headers[i].Get(name)
}

type logs struct {
	mu    sync.Mutex
	lines []string
}

func (l *logs) Warnf(format string, args ...any) {
	l.mu.Lock()
	defer l.mu.Unlock()
	l.lines = append(l.lines, fmt.Sprintf(format, args...))
}

type env struct {
	t    *testing.T
	net  *nettest.Network
	eng  *Engine
	logs *logs
	rec  *recorder
	spec *spec.Spec
}

func newEnv(t *testing.T, s *spec.Spec) *env {
	t.Helper()
	network := nettest.New(t)
	l := &logs{}
	return &env{
		t: t, net: network, logs: l, rec: &recorder{}, spec: s,
		eng: New(httpx.NewWithTransport(network.Transport()), l),
	}
}

// serve answers every request at host with the response for its path, or 404.
func (e *env) serve(host string, routes map[string]string) {
	e.net.HandleFunc(host, func(w http.ResponseWriter, r *http.Request) {
		e.rec.add(r)
		body, ok := routes[r.URL.Path]
		if !ok {
			http.NotFound(w, r)
			return
		}
		_, _ = w.Write([]byte(body))
	})
}

func baseSpec() *spec.Spec {
	return &spec.Spec{
		Name:           "fake",
		BaseURLs:       []string{"http://a.test", "http://b.test"},
		RequestHeaders: map[string]string{"X-Flavor": "Test"},
		Documents: []spec.Document{
			{Name: "json", Path: "/json", Format: spec.FormatJSON},
			{Name: "text", Path: "/text", Format: spec.FormatText},
			{Name: "mac", Path: "/mac", Format: spec.FormatText},
			{Name: "nic", Path: "/nic/{mac}", Format: spec.FormatJSON, Params: map[string]string{"mac": "mac"}},
		},
		Keys: map[string]spec.KeyMapping{
			"instance-id": {Document: "json", Expression: ptr("id")},
			"hostname":    {Document: "text"},
			"region":      {Document: "json", Expression: ptr("loc.region")},
			"ipv6":        {Document: "nic", Expression: ptr("ipv6")},
		},
	}
}

func authSpec() *spec.Spec {
	s := baseSpec()
	s.Auth = &spec.Auth{
		Method: "PUT", Path: "/token", ApplyHeader: "X-Token",
		RequestHeaders: map[string]string{"X-Ttl": "60"},
	}
	return s
}

func TestBaseURLFallbackAndMemory(t *testing.T) {
	e := newEnv(t, baseSpec())
	e.serve("b.test", map[string]string{"/text": " web-1 \n"})
	// a.test has no server and refuses connections.
	for i := 0; i < 2; i++ {
		got, err := e.eng.Resolve(e.spec, "hostname", timeout)
		if err != nil || got != "web-1" {
			t.Fatalf("got %q, %v", got, err)
		}
		e.eng.documents = map[documentKey]*document{} // fetch again
	}
	if e.net.Dials("a.test") != 1 || e.net.Dials("b.test") != 2 {
		t.Errorf("a.test dialled %d times and b.test %d; the working URL must be tried first the next time",
			e.net.Dials("a.test"), e.net.Dials("b.test"))
	}
}

func TestHTTPErrorDoesNotMoveToTheNextBaseURL(t *testing.T) {
	e := newEnv(t, baseSpec())
	e.serve("a.test", map[string]string{})
	e.serve("b.test", map[string]string{"/text": "never"})
	_, err := e.eng.Request(e.spec, "GET", "/text", timeout)
	if !isUnavailable(err) || errs.StatusOf(err) != 404 {
		t.Fatalf("got %v", err)
	}
	if e.net.Dials("b.test") != 0 {
		t.Error("b.test must not be tried after a.test answered 404")
	}
}

func TestEveryBaseURLUnreachable(t *testing.T) {
	e := newEnv(t, baseSpec())
	_, err := e.eng.Request(e.spec, "GET", "/text", timeout)
	if !isUnavailable(err) || errs.StatusOf(err) != 0 {
		t.Fatalf("got %v", err)
	}
	if !strings.HasPrefix(err.Error(), "fake: no metadata service reachable (GET http://b.test/text failed: ") {
		t.Errorf("message %q should end with the last error", err)
	}
	s := baseSpec()
	s.BaseURLs = nil
	_, err = e.eng.Request(s, "GET", "/text", timeout)
	if !isUnavailable(err) || err.Error() != "fake: no base_urls to query" {
		t.Errorf("got %v", err)
	}
}

func TestRequestHeadersAreSent(t *testing.T) {
	e := newEnv(t, baseSpec())
	e.serve("a.test", map[string]string{"/text": "x"})
	if _, err := e.eng.Request(e.spec, "GET", "/text", timeout); err != nil {
		t.Fatal(err)
	}
	if e.rec.header(0, "X-Flavor") != "Test" {
		t.Errorf("headers: %v", e.rec.headers)
	}
}

func TestTokenFlow(t *testing.T) {
	e := newEnv(t, authSpec())
	e.net.HandleFunc("a.test", func(w http.ResponseWriter, r *http.Request) {
		e.rec.add(r)
		switch {
		case r.Method == "PUT" && r.URL.Path == "/token":
			_, _ = w.Write([]byte("  secret-token \n"))
		case r.Header.Get("X-Token") == "secret-token":
			_, _ = w.Write([]byte("ok " + r.URL.Path))
		default:
			w.WriteHeader(401)
		}
	})
	for _, path := range []string{"/one", "/two"} {
		resp, err := e.eng.Request(e.spec, "GET", path, timeout)
		if err != nil || resp.Body != "ok "+path {
			t.Fatalf("%s: got %+v, %v", path, resp, err)
		}
	}
	if got := e.rec.all(); len(got) != 3 || got[0] != "PUT /token" {
		t.Errorf("requests %v: the token must be fetched once and first", got)
	}
	// The token request has the provider headers, and the flow's headers win.
	if e.rec.header(0, "X-Ttl") != "60" || e.rec.header(0, "X-Flavor") != "Test" {
		t.Errorf("token request headers: %v", e.rec.headers[0])
	}
	if e.rec.header(1, "X-Flavor") != "Test" || e.rec.header(1, "X-Ttl") != "" {
		t.Errorf("plain request headers: %v", e.rec.headers[1])
	}
}

func TestAuthHeadersOverrideProviderHeaders(t *testing.T) {
	s := authSpec()
	s.RequestHeaders["X-Ttl"] = "provider"
	e := newEnv(t, s)
	e.serve("a.test", map[string]string{"/token": "t", "/x": "x"})
	if _, err := e.eng.Request(s, "GET", "/x", timeout); err != nil {
		t.Fatal(err)
	}
	if got := e.rec.header(0, "X-Ttl"); got != "60" {
		t.Errorf("X-Ttl = %q, want the flow's value", got)
	}
}

func TestNoTokenFlowWithoutAuth(t *testing.T) {
	e := newEnv(t, baseSpec())
	e.serve("a.test", map[string]string{"/x": "x"})
	if _, err := e.eng.Request(e.spec, "GET", "/x", timeout); err != nil || e.rec.count("PUT") != 0 {
		t.Errorf("got %v, requests %v", err, e.rec.all())
	}
}

func TestFailedTokenFlowFallsBackToPlainRequestsAndWarnsOnce(t *testing.T) {
	e := newEnv(t, authSpec())
	e.net.HandleFunc("a.test", func(w http.ResponseWriter, r *http.Request) {
		e.rec.add(r)
		if r.Method == "PUT" {
			w.WriteHeader(405) // IMDSv1 only
			return
		}
		_, _ = w.Write([]byte("v1 " + r.Header.Get("X-Token")))
	})
	for i := 0; i < 2; i++ {
		resp, err := e.eng.Request(e.spec, "GET", "/x", timeout)
		if err != nil || resp.Body != "v1 " {
			t.Fatalf("got %+v, %v", resp, err)
		}
	}
	if e.rec.count("PUT") != 1 {
		t.Errorf("the failed token flow must not be retried: %v", e.rec.all())
	}
	if len(e.logs.lines) != 1 || !strings.HasPrefix(e.logs.lines[0], "fake: token request failed (PUT http://a.test/token returned HTTP 405") {
		t.Errorf("logs %q", e.logs.lines)
	}
}

func TestBlankTokenMeansNoToken(t *testing.T) {
	e := newEnv(t, authSpec())
	e.net.HandleFunc("a.test", func(w http.ResponseWriter, r *http.Request) {
		e.rec.add(r)
		if r.Method == "PUT" {
			_, _ = w.Write([]byte(" \n"))
			return
		}
		_, _ = w.Write([]byte("[" + r.Header.Get("X-Token") + "]"))
	})
	resp, err := e.eng.Request(e.spec, "GET", "/x", timeout)
	if err != nil || resp.Body != "[]" {
		t.Errorf("got %+v, %v", resp, err)
	}
}

func TestExpiredTokenIsReplacedOnce(t *testing.T) {
	e := newEnv(t, authSpec())
	var mu sync.Mutex
	issued := 0
	e.net.HandleFunc("a.test", func(w http.ResponseWriter, r *http.Request) {
		e.rec.add(r)
		mu.Lock()
		defer mu.Unlock()
		if r.Method == "PUT" {
			issued++
			_, _ = w.Write([]byte(fmt.Sprintf("token-%d", issued)))
			return
		}
		if r.Header.Get("X-Token") != "token-2" {
			w.WriteHeader(401)
			return
		}
		_, _ = w.Write([]byte("ok"))
	})
	resp, err := e.eng.Request(e.spec, "GET", "/x", timeout)
	if err != nil || resp.Body != "ok" {
		t.Fatalf("got %+v, %v", resp, err)
	}
	if got := e.rec.all(); len(got) != 4 || got[0] != "PUT /token" || got[2] != "PUT /token" {
		t.Errorf("requests %v", got)
	}
	// The new token is kept.
	if _, err := e.eng.Request(e.spec, "GET", "/y", timeout); err != nil || e.rec.count("PUT") != 2 {
		t.Errorf("got %v, requests %v", err, e.rec.all())
	}
}

func TestSecondUnauthorizedIsAnError(t *testing.T) {
	e := newEnv(t, authSpec())
	e.net.HandleFunc("a.test", func(w http.ResponseWriter, r *http.Request) {
		e.rec.add(r)
		if r.Method == "PUT" {
			_, _ = w.Write([]byte("t"))
			return
		}
		w.WriteHeader(401)
	})
	_, err := e.eng.Request(e.spec, "GET", "/x", timeout)
	if errs.StatusOf(err) != 401 {
		t.Errorf("got %v", err)
	}
	if got := e.rec.all(); len(got) != 4 {
		t.Errorf("exactly one retry is allowed: %v", got)
	}
}

func TestTokenRefreshThatFailsFallsBackToAPlainRequest(t *testing.T) {
	e := newEnv(t, authSpec())
	var mu sync.Mutex
	puts := 0
	e.net.HandleFunc("a.test", func(w http.ResponseWriter, r *http.Request) {
		e.rec.add(r)
		mu.Lock()
		defer mu.Unlock()
		if r.Method == "PUT" {
			if puts++; puts > 1 {
				w.WriteHeader(500)
				return
			}
			_, _ = w.Write([]byte("t"))
			return
		}
		if r.Header.Get("X-Token") != "" {
			w.WriteHeader(401)
			return
		}
		_, _ = w.Write([]byte("plain"))
	})
	resp, err := e.eng.Request(e.spec, "GET", "/x", timeout)
	if err != nil || resp.Body != "plain" {
		t.Errorf("got %+v, %v", resp, err)
	}
}

// On AWS a container behind a hop limit of 1 never gets the token response, and
// then IMDSv2-only instances reject the plain request.
func TestHopLimitHint(t *testing.T) {
	for _, tc := range []struct {
		name   string
		put    func(w http.ResponseWriter, r *http.Request)
		get    int
		status int
		hint   bool
	}{
		{"token timeout then 401", func(w http.ResponseWriter, r *http.Request) { <-r.Context().Done() }, 401, 401, true},
		{"token timeout then 403", func(w http.ResponseWriter, r *http.Request) { <-r.Context().Done() }, 403, 403, true},
		{"token timeout then 404", func(w http.ResponseWriter, r *http.Request) { <-r.Context().Done() }, 404, 404, false},
		{"token refused is not a timeout", func(w http.ResponseWriter, r *http.Request) { w.WriteHeader(403) }, 401, 401, false},
	} {
		t.Run(tc.name, func(t *testing.T) {
			s := authSpec()
			s.BaseURLs = []string{"http://a.test"} // one address, like EC2
			e := newEnv(t, s)
			e.net.HandleFunc("a.test", func(w http.ResponseWriter, r *http.Request) {
				if r.Method == "PUT" {
					tc.put(w, r)
					return
				}
				w.WriteHeader(tc.get)
			})
			_, err := e.eng.Request(s, "GET", "/x", 150*time.Millisecond)
			if !isUnavailable(err) || errs.StatusOf(err) != tc.status {
				t.Fatalf("got %v", err)
			}
			if got := strings.Contains(err.Error(), HopLimitHint); got != tc.hint {
				t.Errorf("hint present = %v, want %v: %v", got, tc.hint, err)
			}
			if tc.hint && !strings.HasPrefix(err.Error(), "fake: GET http://a.test/x returned HTTP ") {
				t.Errorf("message %q", err)
			}
		})
	}
}

func TestTokenTimeoutOnTheLastBaseURLCounts(t *testing.T) {
	// The Python code looks at the error that the last base URL gave, so a
	// timeout on the first one followed by a refusal on the second is not a
	// timeout.
	e := newEnv(t, authSpec())
	e.net.BlackHole("a.test")
	e.net.HandleFunc("b.test", func(w http.ResponseWriter, r *http.Request) {
		if r.Method == "PUT" {
			w.WriteHeader(500)
			return
		}
		w.WriteHeader(401)
	})
	_, err := e.eng.Request(e.spec, "GET", "/x", 150*time.Millisecond)
	if err == nil || strings.Contains(err.Error(), HopLimitHint) {
		t.Errorf("got %v", err)
	}
}

func TestDocuments(t *testing.T) {
	e := newEnv(t, baseSpec())
	e.serve("a.test", map[string]string{
		"/text": "  hello \n",
		"/json": `{"id": 1234567890123456789, "loc": {"region": "eu"}}`,
	})
	if got, err := e.eng.document(e.spec, "text", timeout); err != nil || got.value != "hello" {
		t.Errorf("text: %+v, %v", got, err)
	}
	if got, err := e.eng.document(e.spec, "json", timeout); err != nil || got.value.(map[string]any)["loc"] == nil {
		t.Errorf("json: %+v, %v", got, err)
	}
	for i := 0; i < 3; i++ {
		_, _ = e.eng.document(e.spec, "text", timeout)
	}
	if e.rec.count("GET /text") != 1 {
		t.Errorf("a document is fetched once: %v", e.rec.all())
	}
}

func TestInvalidJSONIsMetadataUnavailableAndNotCached(t *testing.T) {
	e := newEnv(t, baseSpec())
	e.serve("a.test", map[string]string{"/json": "{nope"})
	for i := 0; i < 2; i++ {
		_, err := e.eng.document(e.spec, "json", timeout)
		if !isUnavailable(err) || errs.StatusOf(err) != 0 || !strings.HasPrefix(err.Error(), "fake: document 'json' is not valid JSON: ") {
			t.Fatalf("got %v", err)
		}
	}
	if e.rec.count("GET /json") != 2 {
		t.Errorf("a failure must not be cached: %v", e.rec.all())
	}
}

func TestDocumentPathParamsAreFetchedAndQuoted(t *testing.T) {
	e := newEnv(t, baseSpec())
	e.net.HandleFunc("a.test", func(w http.ResponseWriter, r *http.Request) {
		e.rec.add(r)
		switch r.URL.Path {
		case "/mac":
			_, _ = w.Write([]byte(" 00:16:3e:../x y?z=1 \n"))
		case "/nic/00:16:3e:../x y?z=1":
			_, _ = w.Write([]byte(`{"ipv6": "2001:db8::1"}`))
		default:
			http.NotFound(w, r)
		}
	})
	got, err := e.eng.Resolve(e.spec, "ipv6", timeout)
	if err != nil || got != "2001:db8::1" {
		t.Fatalf("got %q, %v", got, err)
	}
	want := []string{"GET /mac", "GET /nic/00:16:3e:..%2Fx%20y%3Fz%3D1"}
	if r := e.rec.all(); len(r) != 2 || r[0] != want[0] || r[1] != want[1] {
		t.Errorf("requests %q, want %q", r, want)
	}
}

func TestParamFailureStopsTheDocument(t *testing.T) {
	e := newEnv(t, baseSpec())
	e.serve("a.test", map[string]string{})
	_, err := e.eng.document(e.spec, "nic", timeout)
	if errs.StatusOf(err) != 404 || e.rec.count("GET /nic") != 0 {
		t.Errorf("got %v, requests %v", err, e.rec.all())
	}
}

func TestBadPathTemplate(t *testing.T) {
	s := baseSpec()
	s.Documents = append(s.Documents, spec.Document{Name: "bad", Path: "/{x", Format: spec.FormatText})
	e := newEnv(t, s)
	if _, err := e.eng.document(s, "bad", timeout); !errs.Is(err, errs.Usage) {
		t.Errorf("got %v", err)
	}
}

func TestEvaluate(t *testing.T) {
	e := newEnv(t, baseSpec())
	e.serve("a.test", map[string]string{
		"/json": `{"id": 7, "loc": {"region": "eu", "zone": "eu-1a"}, "z": 1}`,
		"/text": "plain",
	})
	result, err := e.eng.Evaluate(e.spec, ptr("loc.region"), nil, timeout) // primary document is json
	if err != nil {
		t.Fatal(err)
	}
	if text, ok := result.String(); !ok || text != "eu" {
		t.Errorf("got %v", result.Value)
	}
	whole, err := e.eng.Evaluate(e.spec, nil, ptr("json"), timeout)
	if err != nil {
		t.Fatal(err)
	}
	if text, _ := whole.JSON(false); text != `{"id":7,"loc":{"region":"eu","zone":"eu-1a"},"z":1}` {
		t.Errorf("whole document: %s", text)
	}
	if text, _ := whole.JSON(true); !strings.HasPrefix(text, "{\n  \"id\": 7,\n") {
		t.Errorf("indented: %s", text)
	}
	if _, ok := whole.String(); ok {
		t.Error("an object is not a string")
	}
	onText, err := e.eng.Evaluate(e.spec, ptr("length(@)"), ptr("text"), timeout)
	if text, _ := onText.JSON(false); err != nil || text != "5" {
		t.Errorf("got %v, %v", text, err)
	}
}

func TestEvaluateErrors(t *testing.T) {
	e := newEnv(t, baseSpec())
	e.serve("a.test", map[string]string{"/json": `{}`})
	if _, err := e.eng.Evaluate(e.spec, nil, ptr("nope"), timeout); !errs.Is(err, errs.Usage) ||
		err.Error() != "unknown document 'nope'" {
		t.Errorf("unknown document: %v", err)
	}
	if e.rec.count("GET") != 0 {
		t.Error("an unknown document must not cause a request")
	}
	if _, err := e.eng.Evaluate(e.spec, ptr("a.["), nil, timeout); !errs.Is(err, errs.Usage) {
		t.Errorf("bad expression: %v", err)
	}
	empty := &spec.Spec{Name: "empty"}
	if _, err := e.eng.Evaluate(empty, nil, nil, timeout); !errs.Is(err, errs.Usage) ||
		err.Error() != "empty: the provider defines no documents" {
		t.Errorf("no documents: %v", err)
	}
	if _, err := e.eng.Raw(empty, nil, timeout); !errs.Is(err, errs.Usage) {
		t.Errorf("raw with no documents: %v", err)
	}
	if _, err := e.eng.Raw(e.spec, ptr("nope"), timeout); !errs.Is(err, errs.Usage) {
		t.Errorf("raw with an unknown document: %v", err)
	}
}

func TestResolve(t *testing.T) {
	e := newEnv(t, baseSpec())
	e.serve("a.test", map[string]string{
		"/json": `{"id": 1234567890123456789, "loc": {"region": " eu-1 ", "list": [1, "a"], "n": 0, "f": false, "e": "", "l": [], "o": {}, "nul": null}}`,
		"/text": "\n web-1 \n",
	})
	e.spec.Keys["big"] = spec.KeyMapping{Document: "json", Expression: ptr("id")}
	e.spec.Keys["obj"] = spec.KeyMapping{Document: "json", Expression: ptr("loc")}
	for key, want := range map[string]string{
		"hostname": "web-1",
		"region":   "eu-1",
		"big":      "1234567890123456789",
	} {
		if got, err := e.eng.Resolve(e.spec, key, timeout); err != nil || got != want {
			t.Errorf("%s = %q, %v; want %q", key, got, err, want)
		}
	}
	for expression, want := range map[string]string{
		"loc.list": `[1,"a"]`,
		"loc.n":    "0",
		"loc.f":    "false",
		"loc":      `{"region":" eu-1 ","list":[1,"a"],"n":0,"f":false,"e":"","l":[],"o":{},"nul":null}`,
	} {
		e.spec.Keys["x"] = spec.KeyMapping{Document: "json", Expression: ptr(expression)}
		if got, err := e.eng.Resolve(e.spec, "x", timeout); err != nil || got != want {
			t.Errorf("%s = %q, %v; want %q", expression, got, err, want)
		}
	}
}

func TestResolveEmptyValuesAreNotAvailable(t *testing.T) {
	e := newEnv(t, baseSpec())
	e.serve("a.test", map[string]string{
		"/json": `{"e": "", "blank": "  ", "l": [], "o": {}, "nul": null}`,
		"/text": "  \n",
	})
	for _, expression := range []string{"e", "blank", "l", "o", "nul", "missing", "missing.deeper"} {
		e.spec.Keys["x"] = spec.KeyMapping{Document: "json", Expression: ptr(expression)}
		_, err := e.eng.Resolve(e.spec, "x", timeout)
		if !errs.Is(err, errs.KeyNotAvailable) || err.Error() != "fake: key 'x' has no value on this instance" {
			t.Errorf("%s: got %v", expression, err)
		}
	}
	if _, err := e.eng.Resolve(e.spec, "hostname", timeout); !errs.Is(err, errs.KeyNotAvailable) {
		t.Errorf("a blank text document: got %v", err)
	}
}

func TestResolveUnmappedKeyNeverTouchesTheNetwork(t *testing.T) {
	e := newEnv(t, baseSpec())
	_, err := e.eng.Resolve(e.spec, "private-ipv6", timeout)
	if !errs.Is(err, errs.KeyNotAvailable) || err.Error() != "fake: key 'private-ipv6' is not available" {
		t.Errorf("got %v", err)
	}
	if e.net.Dials("a.test") != 0 {
		t.Error("an unmapped key must not cause a request")
	}
}

func TestResolveMissingDocumentIsKeyNotAvailable(t *testing.T) {
	e := newEnv(t, baseSpec())
	e.serve("a.test", map[string]string{}) // every path is a 404
	_, err := e.eng.Resolve(e.spec, "hostname", timeout)
	if !errs.Is(err, errs.KeyNotAvailable) || err.Error() != "fake: key 'hostname' has no value on this instance" {
		t.Fatalf("got %v", err)
	}
	if errs.StatusOf(errors.Unwrap(err)) != 404 {
		t.Errorf("the 404 should be the cause: %v", errors.Unwrap(err))
	}
}

func TestResolveOtherFailuresPropagate(t *testing.T) {
	for _, status := range []int{401, 403, 500, 503} {
		e := newEnv(t, baseSpec())
		e.net.HandleFunc("a.test", func(w http.ResponseWriter, r *http.Request) { w.WriteHeader(status) })
		_, err := e.eng.Resolve(e.spec, "hostname", timeout)
		if !isUnavailable(err) || errs.StatusOf(err) != status {
			t.Errorf("status %d: got %v", status, err)
		}
	}
	e := newEnv(t, baseSpec())
	if _, err := e.eng.Resolve(e.spec, "hostname", timeout); !isUnavailable(err) || errs.StatusOf(err) != 0 {
		t.Errorf("unreachable: got %v", err)
	}
}

func TestRawKeepsServiceOrderAndWritesNumbersLikePython(t *testing.T) {
	e := newEnv(t, baseSpec())
	e.serve("a.test", map[string]string{
		"/json": `{"z": 1.0, "a": [1e2, 12345678901234567890], "m": {"y": null, "b": "\u00e9"}}`,
		"/text": " plain \n",
	})
	raw, err := e.eng.Raw(e.spec, nil, timeout)
	if err != nil {
		t.Fatal(err)
	}
	got, err := pycompat.Encode(raw, false)
	if err != nil || got != `{"z":1.0,"a":[100.0,12345678901234567890],"m":{"y":null,"b":"\u00e9"}}` {
		t.Errorf("got %s, %v", got, err)
	}
	if text, err := e.eng.Raw(e.spec, ptr("text"), timeout); err != nil || text != "plain" {
		t.Errorf("text: %v, %v", text, err)
	}
	if _, err := e.eng.Raw(e.spec, ptr("mac"), timeout); !isUnavailable(err) {
		t.Errorf("a missing document: %v", err)
	}
}

func TestEngineStateIsPerProvider(t *testing.T) {
	a, b := baseSpec(), baseSpec()
	b.Name = "other"
	e := newEnv(t, a)
	e.serve("a.test", map[string]string{"/text": "x"})
	if _, err := e.eng.document(a, "text", timeout); err != nil {
		t.Fatal(err)
	}
	if _, err := e.eng.document(b, "text", timeout); err != nil {
		t.Fatal(err)
	}
	if e.rec.count("GET /text") != 2 {
		t.Errorf("documents of different providers must not share a cache: %v", e.rec.all())
	}
}

func TestLoggerWritesBareLines(t *testing.T) {
	var out strings.Builder
	NewLogger(&out).Warnf("%s: %d things", "x", 3)
	if out.String() != "x: 3 things\n" {
		t.Errorf("got %q", out.String())
	}
}

func TestUsageErrorsFromTheHTTPClientPropagate(t *testing.T) {
	s := baseSpec()
	s.BaseURLs = []string{"https://a.test"}
	e := newEnv(t, s)
	if _, err := e.eng.Request(s, "GET", "/x", timeout); !errs.Is(err, errs.Usage) {
		t.Errorf("got %v", err)
	}
	auth := authSpec()
	auth.BaseURLs = []string{"https://a.test"}
	if _, err := e.eng.Request(auth, "GET", "/x", timeout); !errs.Is(err, errs.Usage) {
		t.Errorf("token flow: got %v", err)
	}
}

func TestBaseURLOrderHelper(t *testing.T) {
	e := newEnv(t, baseSpec())
	s := baseSpec()
	s.BaseURLs = []string{"http://1", "http://2", "http://3"}
	e.eng.workingBaseURL["fake"] = "http://3"
	got := e.eng.orderedBaseURLs(s)
	if strings.Join(got, ",") != "http://3,http://1,http://2" || strings.Join(s.BaseURLs, ",") != "http://1,http://2,http://3" {
		t.Errorf("got %v, spec now %v", got, s.BaseURLs)
	}
	e.eng.workingBaseURL["fake"] = "http://gone"
	if got := e.eng.orderedBaseURLs(s); strings.Join(got, ",") != "http://1,http://2,http://3" {
		t.Errorf("an unknown working URL must be ignored: %v", got)
	}
}

func identitySpec() *spec.Spec {
	s := baseSpec()
	s.Identities = []spec.Identity{
		{Name: "token", Path: "/id", Params: []spec.IdentityParam{
			{Name: "aud", Required: true},
			{Name: "fmt", Default: ptr("a"), Choices: []string{"a", "b"}},
			{Name: "nonce"},
		}},
		{Name: "versioned", Path: "/v?api=1", Params: []spec.IdentityParam{{Name: "nonce"}}},
		{Name: "plain", Path: "/plain"},
	}
	return s
}

func TestIdentityQueryInDeclaredOrderAndEncoded(t *testing.T) {
	e := newEnv(t, identitySpec())
	e.serve("a.test", map[string]string{"/id": " jwt \n"})
	got, err := e.eng.FetchIdentity(e.spec, "token", []Param{
		{"nonce", "1 2"}, {"aud", "https://x.test/a b&c=d\n"},
	}, timeout)
	if err != nil || got != "jwt" {
		t.Fatalf("got %q, %v", got, err)
	}
	want := "GET /id?aud=https%3A%2F%2Fx.test%2Fa%20b%26c%3Dd%0A&fmt=a&nonce=1%202"
	if reqs := e.rec.all(); len(reqs) != 1 || reqs[0] != want {
		t.Errorf("requests %q, want %q", reqs, want)
	}
	if e.rec.header(0, "X-Flavor") != "Test" {
		t.Error("the provider headers must be sent")
	}
}

func TestIdentityParamsFollowAnExistingQuery(t *testing.T) {
	e := newEnv(t, identitySpec())
	e.serve("a.test", map[string]string{"/v": "ok", "/plain": "ok"})
	if _, err := e.eng.FetchIdentity(e.spec, "versioned", []Param{{"nonce", "42"}}, timeout); err != nil {
		t.Fatal(err)
	}
	if _, err := e.eng.FetchIdentity(e.spec, "versioned", nil, timeout); err != nil {
		t.Fatal(err)
	}
	if _, err := e.eng.FetchIdentity(e.spec, "plain", nil, timeout); err != nil {
		t.Fatal(err)
	}
	want := []string{"GET /v?api=1&nonce=42", "GET /v?api=1", "GET /plain"}
	if got := e.rec.all(); strings.Join(got, "|") != strings.Join(want, "|") {
		t.Errorf("requests %q, want %q", got, want)
	}
}

func TestIdentityIsNeverCached(t *testing.T) {
	e := newEnv(t, identitySpec())
	e.serve("a.test", map[string]string{"/plain": "ok"})
	for i := 0; i < 2; i++ {
		if _, err := e.eng.FetchIdentity(e.spec, "plain", nil, timeout); err != nil {
			t.Fatal(err)
		}
	}
	if n := e.rec.count("GET /plain"); n != 2 {
		t.Errorf("%d requests, want 2", n)
	}
}

func TestIdentityUsesTheTokenFlow(t *testing.T) {
	s := identitySpec()
	s.Auth = authSpec().Auth
	e := newEnv(t, s)
	e.net.HandleFunc("a.test", func(w http.ResponseWriter, r *http.Request) {
		e.rec.add(r)
		if r.Method == "PUT" {
			_, _ = w.Write([]byte("tok"))
			return
		}
		_, _ = w.Write([]byte("ok"))
	})
	if _, err := e.eng.FetchIdentity(e.spec, "plain", nil, timeout); err != nil {
		t.Fatal(err)
	}
	if got := e.rec.header(1, "X-Token"); got != "tok" {
		t.Errorf("token header %q", got)
	}
}

func TestInvalidIdentityRequests(t *testing.T) {
	cases := []struct {
		name   string
		params []Param
		want   string
	}{
		{"nope", nil, "fake: unknown identity 'nope' (available: token, versioned, plain)"},
		{"token", nil, "identity 'token' needs the parameter 'aud'"},
		{"token", []Param{{"aud", ""}}, "identity 'token': parameter 'aud' must not be empty"},
		{"token", []Param{{"aud", "a"}, {"x", "1"}}, "identity 'token' has no parameter 'x' (available: aud, fmt, nonce)"},
		{"token", []Param{{"aud", "a"}, {"fmt", "c"}}, "identity 'token': parameter 'fmt' must be one of a, b, got 'c'"},
		{"plain", []Param{{"x", "1"}}, "identity 'plain' has no parameter 'x'"},
	}
	for _, tc := range cases {
		e := newEnv(t, identitySpec())
		_, err := e.eng.FetchIdentity(e.spec, tc.name, tc.params, timeout)
		if !errs.Is(err, errs.Usage) || err.Error() != tc.want {
			t.Errorf("%s %v: got %v, want a usage error %q", tc.name, tc.params, err, tc.want)
		}
		if len(e.rec.all()) != 0 {
			t.Errorf("%s: no request may be sent", tc.name)
		}
	}
}

func TestIdentityNotAvailable(t *testing.T) {
	e := newEnv(t, baseSpec())
	_, err := e.eng.FetchIdentity(e.spec, "x", nil, timeout)
	if !errs.Is(err, errs.KeyNotAvailable) || err.Error() != "fake: the provider does not offer an identity" {
		t.Errorf("got %v", err)
	}

	e = newEnv(t, identitySpec())
	e.serve("a.test", map[string]string{"/plain": " \n"})
	_, err = e.eng.FetchIdentity(e.spec, "plain", nil, timeout)
	if !errs.Is(err, errs.KeyNotAvailable) || err.Error() != "fake: identity 'plain' returned nothing" {
		t.Errorf("empty answer: got %v", err)
	}
	_, err = e.eng.FetchIdentity(e.spec, "versioned", nil, timeout) // 404
	if !errs.Is(err, errs.KeyNotAvailable) || err.Error() != "fake: identity 'versioned' is not available on this instance" {
		t.Errorf("404: got %v", err)
	}
}

func TestIdentityServiceFailures(t *testing.T) {
	e := newEnv(t, identitySpec())
	e.net.HandleFunc("a.test", func(w http.ResponseWriter, r *http.Request) {
		http.Error(w, "no", http.StatusForbidden)
	})
	_, err := e.eng.FetchIdentity(e.spec, "plain", nil, timeout)
	if !isUnavailable(err) || errs.StatusOf(err) != http.StatusForbidden {
		t.Errorf("got %v", err)
	}
	e = newEnv(t, identitySpec()) // nothing listens
	_, err = e.eng.FetchIdentity(e.spec, "plain", nil, timeout)
	if !isUnavailable(err) || errs.StatusOf(err) != 0 {
		t.Errorf("unreachable: got %v", err)
	}
}

func TestFetchReturnsTheStrippedBodyAndSendsHeaders(t *testing.T) {
	e := newEnv(t, baseSpec())
	e.serve("a.test", map[string]string{"/a/b": "0/\n1/\n\n", "/q": "x"})
	got, err := e.eng.Fetch(e.spec, "/a/b", timeout)
	if err != nil || got != "0/\n1/" {
		t.Fatalf("got %q, %v", got, err)
	}
	if _, err := e.eng.Fetch(e.spec, "/q?recursive=true&alt=text", timeout); err != nil {
		t.Fatal(err)
	}
	want := []string{"GET /a/b", "GET /q?recursive=true&alt=text"}
	if got := e.rec.all(); strings.Join(got, "|") != strings.Join(want, "|") {
		t.Errorf("requests %q, want %q", got, want)
	}
	if e.rec.header(0, "X-Flavor") != "Test" {
		t.Error("the provider headers must be sent")
	}
}

func TestFetchIsNeverCachedAndMayBeEmpty(t *testing.T) {
	e := newEnv(t, baseSpec())
	e.serve("a.test", map[string]string{"/a": "\n"})
	for i := 0; i < 2; i++ {
		got, err := e.eng.Fetch(e.spec, "/a", timeout)
		if err != nil || got != "" {
			t.Fatalf("got %q, %v", got, err)
		}
	}
	if n := e.rec.count("GET /a"); n != 2 {
		t.Errorf("%d requests, want 2", n)
	}
}

func TestFetchUsesTheTokenFlow(t *testing.T) {
	e := newEnv(t, authSpec())
	e.net.HandleFunc("a.test", func(w http.ResponseWriter, r *http.Request) {
		e.rec.add(r)
		if r.Method == "PUT" {
			_, _ = w.Write([]byte("tok"))
			return
		}
		_, _ = w.Write([]byte("ok"))
	})
	if _, err := e.eng.Fetch(e.spec, "/a", timeout); err != nil {
		t.Fatal(err)
	}
	if got := e.rec.header(1, "X-Token"); got != "tok" {
		t.Errorf("token header %q", got)
	}
}

func TestFetchRejectsInvalidPathsBeforeAnyRequest(t *testing.T) {
	for _, path := range []string{"", "a", "http://x/a", "/a b", "/a\n", "/a\tb", "/\u00e9", "/a\x7f", "/\x00", "/\xff"} {
		e := newEnv(t, baseSpec())
		_, err := e.eng.Fetch(e.spec, path, timeout)
		want := "the path must start with '/' and have only printable ASCII characters and no spaces, got " + pycompat.Repr(path)
		if !errs.Is(err, errs.Usage) || err.Error() != want {
			t.Errorf("%q: got %v, want a usage error %q", path, err, want)
		}
		if len(e.rec.all()) != 0 {
			t.Errorf("%q: no request may be sent", path)
		}
	}
}

func TestFetchErrors(t *testing.T) {
	e := newEnv(t, baseSpec())
	e.serve("a.test", map[string]string{})
	_, err := e.eng.Fetch(e.spec, "/a", timeout)
	if !errs.Is(err, errs.KeyNotAvailable) || err.Error() != "fake: nothing at '/a' (HTTP 404)" {
		t.Errorf("404: got %v", err)
	}
	e = newEnv(t, baseSpec())
	e.net.HandleFunc("a.test", func(w http.ResponseWriter, r *http.Request) {
		http.Error(w, "no", http.StatusForbidden)
	})
	_, err = e.eng.Fetch(e.spec, "/a", timeout)
	if !isUnavailable(err) || errs.StatusOf(err) != http.StatusForbidden {
		t.Errorf("403: got %v", err)
	}
	e = newEnv(t, baseSpec())
	_, err = e.eng.Fetch(e.spec, "/a", timeout)
	if !isUnavailable(err) || errs.StatusOf(err) != 0 {
		t.Errorf("unreachable: got %v", err)
	}
}

func versionedSpec() *spec.Spec {
	s := baseSpec()
	s.APIVersion = &spec.APIVersion{
		Default:  "v1",
		Versions: spec.VersionList{Path: "/versions", Format: spec.ListLines},
	}
	s.Documents = []spec.Document{
		{Name: "json", Path: "/{api_version}/json", Format: spec.FormatJSON},
		{Name: "mac", Path: "/{api_version}/mac", Format: spec.FormatText},
		{Name: "nic", Path: "/{api_version}/nic/{mac}?v={api_version}", Format: spec.FormatJSON, Params: map[string]string{"mac": "mac"}},
	}
	s.Keys = map[string]spec.KeyMapping{
		"instance-id": {Document: "json", Expression: ptr("id")},
		"ipv6":        {Document: "nic", Expression: ptr("ipv6")},
	}
	s.Identities = []spec.Identity{{Name: "t", Path: "/{api_version}/t"}}
	return s
}

func TestAPIVersionInPathsAndCache(t *testing.T) {
	e := newEnv(t, versionedSpec())
	e.serve("a.test", map[string]string{
		"/v1/json": `{"id": "one"}`, "/v2/json": `{"id": "two"}`,
		"/v2/mac": "aa:bb", "/v2/nic/aa:bb": `{"ipv6": "::1"}`,
		"/v1/t": "tok1", "/v9/t": "tok9",
	})
	get := func(version *string, key string) string {
		e.eng.APIVersion = version
		got, err := e.eng.Resolve(e.spec, key, timeout)
		if err != nil {
			t.Fatal(err)
		}
		return got
	}
	if got := get(nil, "instance-id"); got != "one" {
		t.Errorf("default version: %q", got)
	}
	if got := get(ptr("v2"), "instance-id"); got != "two" {
		t.Errorf("v2: %q", got)
	}
	get(nil, "instance-id")
	get(ptr("v2"), "instance-id")
	if n := e.rec.count("GET /v"); n != 2 {
		t.Errorf("%d requests, want 2: each version is cached on its own", n)
	}
	if got := get(ptr("v2"), "ipv6"); got != "::1" {
		t.Errorf("a path that fills placeholders from another document: %q", got)
	}
	if n := e.rec.count("GET /v2/nic/aa:bb?v=v2"); n != 1 {
		t.Errorf("the version goes into the query too: %v", e.rec.all())
	}
	e.eng.APIVersion = nil
	if got, err := e.eng.FetchIdentity(e.spec, "t", nil, timeout); err != nil || got != "tok1" {
		t.Errorf("identity default: %q, %v", got, err)
	}
	e.eng.APIVersion = ptr("v9")
	if got, err := e.eng.FetchIdentity(e.spec, "t", nil, timeout); err != nil || got != "tok9" {
		t.Errorf("identity v9: %q, %v", got, err)
	}
}

func TestInvalidAPIVersions(t *testing.T) {
	for _, bad := range []string{"", "a/b", "a?b", "a&b=c", "a#b", "a b", "../x", "\u00e9"} {
		e := newEnv(t, versionedSpec())
		e.eng.APIVersion = ptr(bad)
		_, err := e.eng.Resolve(e.spec, "instance-id", timeout)
		want := "invalid API version " + pycompat.Repr(bad) + ": use only letters, digits, '.', '_' and '-'"
		if !errs.Is(err, errs.Usage) || err.Error() != want {
			t.Errorf("%q: got %v, want a usage error %q", bad, err, want)
		}
		if len(e.rec.all()) != 0 {
			t.Errorf("%q: no request may be sent", bad)
		}
	}
	e := newEnv(t, baseSpec()) // no API versions
	e.eng.APIVersion = ptr("v1")
	_, err := e.eng.Resolve(e.spec, "hostname", timeout)
	if !errs.Is(err, errs.Usage) || err.Error() != "fake: the provider has no API versions" {
		t.Errorf("got %v", err)
	}
}

func TestAPIVersionsListings(t *testing.T) {
	e := newEnv(t, versionedSpec())
	e.serve("a.test", map[string]string{"/versions": "v1/\n\n beta/ \r\nv2\n"})
	got, err := e.eng.APIVersions(e.spec, timeout)
	if err != nil || strings.Join(got, "|") != "v1|beta|v2" {
		t.Fatalf("got %q, %v", got, err)
	}

	s := versionedSpec()
	s.APIVersion.Versions = spec.VersionList{Path: "/v", Format: spec.ListJSON, Field: ptr("all")}
	e = newEnv(t, s)
	e.serve("a.test", map[string]string{"/v": `{"all": ["2017-03-01", "2025-04-07"]}`})
	got, err = e.eng.APIVersions(e.spec, timeout)
	if err != nil || strings.Join(got, "|") != "2017-03-01|2025-04-07" {
		t.Fatalf("json: got %q, %v", got, err)
	}
	for _, body := range []string{`[]`, `{"x": []}`, `{"all": "no"}`, `{"all": [1]}`} {
		e = newEnv(t, s)
		e.serve("a.test", map[string]string{"/v": body})
		_, err = e.eng.APIVersions(e.spec, timeout)
		if !isUnavailable(err) || err.Error() != "fake: the API version list has no 'all' list" {
			t.Errorf("%s: got %v", body, err)
		}
	}
	e = newEnv(t, s)
	e.serve("a.test", map[string]string{"/v": "<html>"})
	if _, err = e.eng.APIVersions(e.spec, timeout); !isUnavailable(err) ||
		!strings.HasPrefix(err.Error(), "fake: document 'api versions' is not valid JSON: ") {
		t.Errorf("invalid JSON: got %v", err)
	}
}

func TestAPIVersionsErrors(t *testing.T) {
	e := newEnv(t, baseSpec())
	_, err := e.eng.APIVersions(e.spec, timeout)
	if !errs.Is(err, errs.KeyNotAvailable) || err.Error() != "fake: the provider has no API versions" {
		t.Errorf("no versions: got %v", err)
	}
	e = newEnv(t, versionedSpec())
	e.serve("a.test", map[string]string{})
	_, err = e.eng.APIVersions(e.spec, timeout)
	if !errs.Is(err, errs.KeyNotAvailable) || err.Error() != "fake: the service lists no API versions (HTTP 404)" {
		t.Errorf("404: got %v", err)
	}
	e = newEnv(t, versionedSpec())
	_, err = e.eng.APIVersions(e.spec, timeout)
	if !isUnavailable(err) || errs.StatusOf(err) != 0 {
		t.Errorf("unreachable: got %v", err)
	}
}
