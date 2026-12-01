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

// Package nettest is an in-memory network for tests. It serves http.Handlers
// on named addresses over net.Pipe, with real HTTP framing and deadlines, so
// tests need no sockets. An address with no server refuses connections, and a
// black hole address never answers.
package nettest

import (
	"context"
	"errors"
	"net"
	"net/http"
	"os"
	"strings"
	"sync"
	"syscall"
	"testing"
)

// Network routes dials by "host:port".
type Network struct {
	mu        sync.Mutex
	servers   map[string]*pipeListener
	blackhole map[string]bool
	dials     map[string]int
}

// New returns an empty network. Servers started on it stop when the test ends.
func New(t testing.TB) *Network {
	t.Helper()
	n := &Network{
		servers:   map[string]*pipeListener{},
		blackhole: map[string]bool{},
		dials:     map[string]int{},
	}
	t.Cleanup(n.close)
	return n
}

// Addr returns "host:port" for a host or "host:port" string. The default port
// is 80. An IPv6 address can be written with or without brackets.
func Addr(hostport string) string {
	if _, _, err := net.SplitHostPort(hostport); err == nil {
		return hostport
	}
	return net.JoinHostPort(strings.Trim(hostport, "[]"), "80")
}

// Handle serves handler at the address.
func (n *Network) Handle(hostport string, handler http.Handler) {
	listener := &pipeListener{conns: make(chan net.Conn), done: make(chan struct{})}
	server := &http.Server{Handler: handler}
	go func() { _ = server.Serve(listener) }()
	n.mu.Lock()
	defer n.mu.Unlock()
	n.servers[Addr(hostport)] = listener
}

// HandleFunc serves a function at the address.
func (n *Network) HandleFunc(hostport string, f func(http.ResponseWriter, *http.Request)) {
	n.Handle(hostport, http.HandlerFunc(f))
}

// BlackHole makes dials to the address wait until their context ends, like a
// packet filter that drops everything.
func (n *Network) BlackHole(hostport string) {
	n.mu.Lock()
	defer n.mu.Unlock()
	n.blackhole[Addr(hostport)] = true
}

// Dials returns how many connections were attempted to the address.
func (n *Network) Dials(hostport string) int {
	n.mu.Lock()
	defer n.mu.Unlock()
	return n.dials[Addr(hostport)]
}

// Transport returns a transport that dials this network.
func (n *Network) Transport() *http.Transport {
	return &http.Transport{DialContext: n.dial, DisableKeepAlives: true}
}

func (n *Network) dial(ctx context.Context, _, addr string) (net.Conn, error) {
	n.mu.Lock()
	n.dials[addr]++
	listener := n.servers[addr]
	hole := n.blackhole[addr]
	n.mu.Unlock()
	if hole {
		<-ctx.Done()
		return nil, &net.OpError{Op: "dial", Net: "tcp", Err: ctx.Err()}
	}
	if listener == nil {
		return nil, &net.OpError{Op: "dial", Net: "tcp", Err: os.NewSyscallError("connect", syscall.ECONNREFUSED)}
	}
	client, server := net.Pipe()
	select {
	case listener.conns <- server:
		return client, nil
	case <-listener.done:
	case <-ctx.Done():
	}
	_ = client.Close()
	_ = server.Close()
	return nil, &net.OpError{Op: "dial", Net: "tcp", Err: os.NewSyscallError("connect", syscall.ECONNREFUSED)}
}

func (n *Network) close() {
	n.mu.Lock()
	defer n.mu.Unlock()
	for _, listener := range n.servers {
		_ = listener.Close()
	}
}

type pipeListener struct {
	conns chan net.Conn
	done  chan struct{}
	once  sync.Once
}

func (l *pipeListener) Accept() (net.Conn, error) {
	select {
	case conn := <-l.conns:
		return conn, nil
	case <-l.done:
		return nil, errors.New("listener closed")
	}
}

func (l *pipeListener) Close() error {
	l.once.Do(func() { close(l.done) })
	return nil
}

func (l *pipeListener) Addr() net.Addr { return pipeAddr{} }

type pipeAddr struct{}

func (pipeAddr) Network() string { return "pipe" }
func (pipeAddr) String() string  { return "pipe" }
