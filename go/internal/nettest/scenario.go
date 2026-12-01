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

package nettest

import (
	"fmt"
	"io"
	"net"
	"net/http"
	"os"
	"strings"
	"sync"
	"syscall"
)

// A Scenario is a fake metadata service described as data, so that the Go and
// the Python tests can replay the same one. It is the Go side of FakeImds in
// tests/conftest.py, and it has the same rules:
//
//   - A request for a (method, URL) with no route cannot connect.
//   - A route can require a header. Without it the answer is 401, whatever
//     the outcomes are.
//   - A route has a list of outcomes that are used one after another, and the
//     last one repeats.
//   - An outcome is an HTTP status with a body, or a failure to connect, or a
//     timeout.

// Outcome is one answer of a route. Error is "", "unreachable" or "timeout".
type Outcome struct {
	Status int    `json:"status"`
	Body   string `json:"body"`
	Error  string `json:"error"`
}

// Route is what a (method, URL) answers.
type Route struct {
	Method        string    `json:"method"`
	URL           string    `json:"url"`
	Outcomes      []Outcome `json:"outcomes"`
	RequireHeader string    `json:"require_header"`
}

// Scenario is a RoundTripper that answers from routes.
type Scenario struct {
	mu     sync.Mutex
	routes map[string]*scenarioRoute
	calls  []string
}

type scenarioRoute struct {
	Route
	next int
}

// NewScenario returns a Scenario with the given routes.
func NewScenario(routes []Route) *Scenario {
	s := &Scenario{routes: map[string]*scenarioRoute{}}
	for _, route := range routes {
		s.routes[route.Method+" "+route.URL] = &scenarioRoute{Route: route}
	}
	return s
}

// Calls returns the requests that were made, as "METHOD URL".
func (s *Scenario) Calls() []string {
	s.mu.Lock()
	defer s.mu.Unlock()
	return append([]string(nil), s.calls...)
}

type timeoutError struct{}

func (timeoutError) Error() string   { return "timed out" }
func (timeoutError) Timeout() bool   { return true }
func (timeoutError) Temporary() bool { return true }

var _ net.Error = timeoutError{}

// RoundTrip answers a request from the routes.
func (s *Scenario) RoundTrip(req *http.Request) (*http.Response, error) {
	key := req.Method + " " + req.URL.String()
	s.mu.Lock()
	s.calls = append(s.calls, key)
	route := s.routes[key]
	var outcome Outcome
	if route != nil && len(route.Outcomes) > 0 {
		outcome = route.Outcomes[min(route.next, len(route.Outcomes)-1)]
		route.next++
	}
	s.mu.Unlock()
	if route == nil || len(route.Outcomes) == 0 {
		return nil, unreachable()
	}
	if route.RequireHeader != "" && req.Header.Get(route.RequireHeader) == "" {
		return reply(401, ""), nil
	}
	switch outcome.Error {
	case "":
		return reply(outcome.Status, outcome.Body), nil
	case "unreachable":
		return nil, unreachable()
	case "timeout":
		return nil, &net.OpError{Op: "dial", Net: "tcp", Err: timeoutError{}}
	}
	return nil, fmt.Errorf("unknown outcome error %q", outcome.Error)
}

func unreachable() error {
	return &net.OpError{Op: "dial", Net: "tcp", Err: os.NewSyscallError("connect", syscall.ECONNREFUSED)}
}

func reply(status int, body string) *http.Response {
	return &http.Response{
		StatusCode: status,
		Status:     fmt.Sprintf("%d %s", status, http.StatusText(status)),
		Proto:      "HTTP/1.1", ProtoMajor: 1, ProtoMinor: 1,
		Header:        http.Header{},
		Body:          io.NopCloser(strings.NewReader(body)),
		ContentLength: int64(len(body)),
	}
}
