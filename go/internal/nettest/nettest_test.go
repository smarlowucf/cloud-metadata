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
	"context"
	"io"
	"net/http"
	"strings"
	"testing"
	"time"
)

func get(t *testing.T, n *Network, url string, timeout time.Duration) (string, error) {
	t.Helper()
	client := &http.Client{Transport: n.Transport(), Timeout: timeout}
	resp, err := client.Get(url)
	if err != nil {
		return "", err
	}
	defer resp.Body.Close()
	body, err := io.ReadAll(resp.Body)
	return string(body), err
}

func TestAddr(t *testing.T) {
	for in, want := range map[string]string{
		"imds.test":              "imds.test:80",
		"imds.test:8080":         "imds.test:8080",
		"169.254.169.254":        "169.254.169.254:80",
		"[fd00:ec2::254]":        "[fd00:ec2::254]:80",
		"fd00:ec2::254":          "[fd00:ec2::254]:80",
		"[fd00:ec2::254]:8080":   "[fd00:ec2::254]:8080",
		"::ffff:169.254.169.254": "[::ffff:169.254.169.254]:80",
	} {
		if got := Addr(in); got != want {
			t.Errorf("Addr(%q) = %q, want %q", in, got, want)
		}
	}
}

func TestHandleServesEveryAddressForm(t *testing.T) {
	n := New(t)
	n.HandleFunc("169.254.169.254", func(w http.ResponseWriter, r *http.Request) { _, _ = w.Write([]byte("v4 " + r.URL.Path)) })
	n.Handle("[fd00:ec2::254]", http.HandlerFunc(func(w http.ResponseWriter, r *http.Request) { _, _ = w.Write([]byte("v6")) }))
	if body, err := get(t, n, "http://169.254.169.254/a", time.Second); err != nil || body != "v4 /a" {
		t.Errorf("got %q, %v", body, err)
	}
	if body, err := get(t, n, "http://[fd00:ec2::254]/", time.Second); err != nil || body != "v6" {
		t.Errorf("got %q, %v", body, err)
	}
	if n.Dials("169.254.169.254") != 1 || n.Dials("[fd00:ec2::254]") != 1 || n.Dials("nowhere") != 0 {
		t.Error("dial counts are wrong")
	}
}

func TestUnknownAddressRefuses(t *testing.T) {
	n := New(t)
	_, err := get(t, n, "http://nowhere.test/", time.Second)
	if err == nil || !strings.Contains(err.Error(), "connection refused") {
		t.Errorf("got %v", err)
	}
	if n.Dials("nowhere.test") != 1 {
		t.Errorf("Dials = %d", n.Dials("nowhere.test"))
	}
}

func TestBlackHoleOnlyEndsWithTheContext(t *testing.T) {
	n := New(t)
	n.BlackHole("drop.test")
	start := time.Now()
	_, err := get(t, n, "http://drop.test/", 100*time.Millisecond)
	if err == nil || time.Since(start) < 90*time.Millisecond {
		t.Errorf("got %v after %v", err, time.Since(start))
	}
	ctx, cancel := context.WithTimeout(context.Background(), 20*time.Millisecond)
	defer cancel()
	if _, err := n.dial(ctx, "tcp", "drop.test:80"); err == nil {
		t.Error("a black hole must not connect")
	}
}

func TestClosedServerRefusesAndIsReleased(t *testing.T) {
	n := New(t)
	n.HandleFunc("a.test", func(w http.ResponseWriter, r *http.Request) {})
	n.close()
	_, err := n.dial(context.Background(), "tcp", "a.test:80")
	if err == nil {
		t.Fatal("a closed server must refuse")
	}
	if err := n.servers[Addr("a.test")].Close(); err != nil {
		t.Error("closing twice must be harmless")
	}
	if got := (pipeAddr{}); got.Network() != "pipe" || got.String() != "pipe" {
		t.Error("pipeAddr")
	}
	if (&pipeListener{}).Addr().String() != "pipe" {
		t.Error("listener address")
	}
}
