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

package httpx

import (
	"context"
	"errors"
	"fmt"
	"net"
	"net/http"
	"strings"
	"testing"
	"time"

	"github.com/smarlowucf/cloud-metadata/go/internal/errs"
	"github.com/smarlowucf/cloud-metadata/go/internal/nettest"
)

const host = "imds.test"

// serve starts handler at http://imds.test and returns a client for it.
func serve(t *testing.T, handler http.HandlerFunc) *Client {
	t.Helper()
	network := nettest.New(t)
	network.Handle(host, handler)
	return NewWithTransport(network.Transport())
}

func TestDoReturnsStatusAndBody(t *testing.T) {
	c := serve(t, func(w http.ResponseWriter, r *http.Request) {
		w.WriteHeader(http.StatusAccepted)
		_, _ = w.Write([]byte("héllo\n"))
	})
	resp, err := c.Do("GET", "http://"+host+"/x", nil, time.Second)
	if err != nil || resp.Status != 202 || resp.Body != "héllo\n" {
		t.Errorf("got %+v, %v", resp, err)
	}
}

func TestDoSendsMethodHeadersAndEmptyBody(t *testing.T) {
	var method, ttl, contentLength, path, agent string
	c := serve(t, func(w http.ResponseWriter, r *http.Request) {
		method = r.Method
		ttl = r.Header.Get("x-aws-ec2-metadata-token-ttl-seconds")
		contentLength = r.Header.Get("Content-Length")
		agent = r.Header.Get("User-Agent")
		path = r.URL.RequestURI()
		_, _ = w.Write([]byte("token"))
	})
	headers := map[string]string{"X-aws-ec2-metadata-token-ttl-seconds": "60"}
	resp, err := c.Do("PUT", "http://"+host+"/latest/api/token?a=b", headers, time.Second)
	if err != nil || resp.Body != "token" {
		t.Fatalf("got %+v, %v", resp, err)
	}
	if method != "PUT" || ttl != "60" || path != "/latest/api/token?a=b" || agent != "cloud-metadata" {
		t.Errorf("method=%q ttl=%q path=%q agent=%q", method, ttl, path, agent)
	}
	// AWS rejects a PUT without a length.
	if contentLength != "0" {
		t.Errorf("Content-Length = %q, want 0", contentLength)
	}
}

func TestBadStatusCarriesTheStatus(t *testing.T) {
	for _, status := range []int{301, 304, 400, 401, 404, 500} {
		c := serve(t, func(w http.ResponseWriter, r *http.Request) { w.WriteHeader(status) })
		_, err := c.Do("GET", "http://"+host+"/p", nil, time.Second)
		if !errs.Is(err, errs.MetadataUnavailable) || errs.StatusOf(err) != status {
			t.Errorf("status %d: got %v (status %d)", status, err, errs.StatusOf(err))
			continue
		}
		if want := fmt.Sprintf("GET http://imds.test/p returned HTTP %d", status); err.Error() != want {
			t.Errorf("message %q, want %q", err, want)
		}
	}
}

func TestUnreachableHasNoStatus(t *testing.T) {
	c := NewWithTransport(nettest.New(t).Transport())
	_, err := c.Do("GET", "http://"+host+"/x", nil, time.Second)
	if !errs.Is(err, errs.MetadataUnavailable) || errs.StatusOf(err) != 0 {
		t.Fatalf("got %v", err)
	}
	if IsTimeout(err) {
		t.Error("a refused connection is not a timeout")
	}
	want := "GET http://imds.test/x failed: dial tcp: connect: connection refused"
	if err.Error() != want {
		t.Errorf("message %q, want %q", err, want)
	}
}

func TestTimeoutWhenTheServerNeverAnswers(t *testing.T) {
	c := serve(t, func(w http.ResponseWriter, r *http.Request) { <-r.Context().Done() })
	start := time.Now()
	_, err := c.Do("GET", "http://"+host+"/", nil, 100*time.Millisecond)
	if !errs.Is(err, errs.MetadataUnavailable) || errs.StatusOf(err) != 0 {
		t.Fatalf("got %v", err)
	}
	if !IsTimeout(err) {
		t.Errorf("IsTimeout(%v) = false", err)
	}
	if !strings.HasSuffix(err.Error(), "failed: timed out") {
		t.Errorf("message %q", err)
	}
	if time.Since(start) > 3*time.Second {
		t.Errorf("took %v", time.Since(start))
	}
}

func TestTimeoutWhenTheAddressDropsPackets(t *testing.T) {
	network := nettest.New(t)
	network.BlackHole(host)
	_, err := NewWithTransport(network.Transport()).Do("GET", "http://"+host+"/", nil, 100*time.Millisecond)
	if err == nil || !IsTimeout(err) || errs.StatusOf(err) != 0 {
		t.Errorf("got %v", err)
	}
}

func TestSlowBodyTimesOut(t *testing.T) {
	c := serve(t, func(w http.ResponseWriter, r *http.Request) {
		w.Header().Set("Content-Length", "100")
		_, _ = w.Write([]byte("partial"))
		w.(http.Flusher).Flush()
		<-r.Context().Done()
	})
	_, err := c.Do("GET", "http://"+host+"/", nil, 100*time.Millisecond)
	if err == nil || !IsTimeout(err) {
		t.Errorf("got %v", err)
	}
}

func TestBodyMustBeUTF8(t *testing.T) {
	c := serve(t, func(w http.ResponseWriter, r *http.Request) { _, _ = w.Write([]byte{0xff, 0xfe}) })
	_, err := c.Do("GET", "http://"+host+"/", nil, time.Second)
	if !errs.Is(err, errs.MetadataUnavailable) || !strings.Contains(err.Error(), "not UTF-8") {
		t.Errorf("got %v", err)
	}
}

func TestOnlyHTTPIsAllowed(t *testing.T) {
	for _, url := range []string{"https://x/", "ftp://x/", "file:///etc/passwd", "x", "", "http://[::1"} {
		_, err := New().Do("GET", url, nil, time.Second)
		if !errs.Is(err, errs.Usage) {
			t.Errorf("Do(%q): got %v", url, err)
		}
	}
	if err := CheckScheme("HTTP://169.254.169.254"); err != nil {
		t.Errorf("the scheme is not case sensitive: %v", err)
	}
}

func TestInvalidMethod(t *testing.T) {
	if _, err := New().Do("BAD METHOD", "http://127.0.0.1/", nil, time.Second); !errs.Is(err, errs.Usage) {
		t.Errorf("got %v", err)
	}
}

func TestRedirects(t *testing.T) {
	c := serve(t, func(w http.ResponseWriter, r *http.Request) {
		switch r.URL.Path {
		case "/start":
			http.Redirect(w, r, "/end", http.StatusFound)
		case "/loop":
			http.Redirect(w, r, "/loop", http.StatusFound)
		case "/https":
			http.Redirect(w, r, "https://example.invalid/", http.StatusFound)
		default:
			_, _ = w.Write([]byte("end"))
		}
	})
	if resp, err := c.Do("GET", "http://"+host+"/start", nil, time.Second); err != nil || resp.Body != "end" {
		t.Errorf("a redirect is followed: got %+v, %v", resp, err)
	}
	for path, reason := range map[string]string{
		"/loop":  "too many redirects",
		"/https": "redirect to 'https://example.invalid/'",
	} {
		_, err := c.Do("GET", "http://"+host+path, nil, time.Second)
		if !errs.Is(err, errs.MetadataUnavailable) || errs.StatusOf(err) != 0 ||
			!strings.HasSuffix(err.Error(), reason) {
			t.Errorf("%s: got %v, want an error ending in %q", path, err, reason)
		}
	}
}

// A metadata service is link-local, so a proxy from the environment must never
// get the request. The real transport settings are used and only the dialer is
// replaced, to see which address the client connects to.
func TestEnvironmentProxyIsNeverUsed(t *testing.T) {
	for _, name := range []string{"HTTP_PROXY", "http_proxy", "ALL_PROXY", "all_proxy"} {
		t.Setenv(name, "http://192.0.2.2:3128")
	}
	t.Setenv("NO_PROXY", "")
	t.Setenv("no_proxy", "")
	var dialled []string
	transport := newTransport()
	transport.DialContext = func(_ context.Context, _, addr string) (net.Conn, error) {
		dialled = append(dialled, addr)
		return nil, errors.New("no network in this test")
	}
	_, err := NewWithTransport(transport).Do("GET", "http://192.0.2.1:9/", nil, time.Second)
	if err == nil {
		t.Fatal("the dial always fails")
	}
	if len(dialled) != 1 || dialled[0] != "192.0.2.1:9" {
		t.Errorf("dialled %v, want only the target 192.0.2.1:9 and not the proxy", dialled)
	}
	if New().transport.(*http.Transport).Proxy != nil {
		t.Error("the transport must not have a proxy function")
	}
}

func TestJoinURL(t *testing.T) {
	cases := []struct{ base, path, want string }{
		{"http://169.254.169.254", "/latest/meta-data/", "http://169.254.169.254/latest/meta-data/"},
		{"http://169.254.169.254/", "/x", "http://169.254.169.254/x"},
		{"http://169.254.169.254///", "/x", "http://169.254.169.254/x"},
		{"http://[fd00:ec2::254]", "/x", "http://[fd00:ec2::254]/x"},
		{"http://metadata.google.internal", "/a?b=c", "http://metadata.google.internal/a?b=c"},
	}
	for _, tc := range cases {
		got, err := JoinURL(tc.base, tc.path)
		if err != nil || got != tc.want {
			t.Errorf("JoinURL(%q, %q) = %q, %v; want %q", tc.base, tc.path, got, err, tc.want)
		}
	}
	for _, bad := range [][2]string{{"https://x", "/p"}, {"ftp://x", "/p"}, {"http://x", "p"}, {"http://x", ""}} {
		if _, err := JoinURL(bad[0], bad[1]); !errs.Is(err, errs.Usage) {
			t.Errorf("JoinURL(%q, %q): got %v", bad[0], bad[1], err)
		}
	}
}

func TestIsTimeoutOnPlainErrors(t *testing.T) {
	if IsTimeout(nil) || IsTimeout(errs.New(errs.Usage, "x")) {
		t.Error("not a timeout")
	}
}
