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

// Package httpx is the small HTTP client for instance metadata services.
//
// Only the http scheme is used, because metadata services are link-local and
// do not speak TLS. Proxies from the environment are never used.
package httpx

import (
	"context"
	"errors"
	"fmt"
	"io"
	"net"
	"net/http"
	"net/url"
	"os"
	"strings"
	"time"
	"unicode/utf8"

	"github.com/smarlowucf/cloud-metadata/go/internal/errs"
	"github.com/smarlowucf/cloud-metadata/go/internal/pycompat"
)

// DefaultTimeout is how long one request may take.
const DefaultTimeout = 2 * time.Second

const maxRedirects = 10

// Response is a successful (2xx) response.
type Response struct {
	Status int
	Body   string
}

// Client sends requests to metadata services.
type Client struct {
	transport http.RoundTripper
}

// New returns a client. Its transport has no proxy, so http_proxy and friends
// are ignored, and it does not keep connections open.
func New() *Client { return &Client{transport: newTransport()} }

func newTransport() *http.Transport {
	return &http.Transport{
		Proxy:             nil,
		DialContext:       (&net.Dialer{}).DialContext,
		DisableKeepAlives: true,
	}
}

// NewWithTransport returns a client that sends its requests through rt. Tests
// use it to reach an in-memory network.
func NewWithTransport(rt http.RoundTripper) *Client { return &Client{transport: rt} }

// CheckScheme returns a Usage error unless rawURL is an http URL.
func CheckScheme(rawURL string) error {
	u, err := url.Parse(rawURL)
	if err != nil || u.Scheme != "http" {
		return errs.New(errs.Usage, "only http URLs are allowed, got %s", pycompat.Repr(rawURL))
	}
	return nil
}

// JoinURL joins a base URL and an absolute path. The base URL can use an IPv4
// address, an IPv6 address in brackets or a DNS name. A trailing "/" on the
// base URL is ignored.
func JoinURL(baseURL, path string) (string, error) {
	if err := CheckScheme(baseURL); err != nil {
		return "", err
	}
	if !strings.HasPrefix(path, "/") {
		return "", errs.New(errs.Usage, "path must start with '/', got %s", pycompat.Repr(path))
	}
	return strings.TrimRight(baseURL, "/") + path, nil
}

// IsTimeout reports whether err, or an error it wraps, is a timeout.
func IsTimeout(err error) bool {
	for ; err != nil; err = errors.Unwrap(err) {
		if errors.Is(err, context.DeadlineExceeded) || errors.Is(err, os.ErrDeadlineExceeded) {
			return true
		}
		if netErr, ok := err.(net.Error); ok && netErr.Timeout() {
			return true
		}
	}
	return false
}

// Do sends one request and returns the response.
//
// It returns a Usage error if rawURL is not an http URL, and a
// MetadataUnavailable error if the service is unreachable, times out, sends a
// body that is not UTF-8 or answers with a status outside 2xx. For a bad
// status the error carries it.
func (c *Client) Do(
	method, rawURL string, headers map[string]string, timeout time.Duration,
) (Response, error) {
	if err := CheckScheme(rawURL); err != nil {
		return Response{}, err
	}
	req, err := http.NewRequest(method, rawURL, nil)
	if err != nil {
		return Response{}, errs.New(errs.Usage, "%s %s: %v", method, rawURL, err)
	}
	req.Header.Set("User-Agent", "cloud-metadata")
	for name, value := range headers {
		req.Header.Set(name, value)
	}
	client := &http.Client{
		Transport: c.transport,
		Timeout:   timeout,
		CheckRedirect: func(next *http.Request, via []*http.Request) error {
			if next.URL.Scheme != "http" {
				return fmt.Errorf("redirect to %s", pycompat.Repr(next.URL.String()))
			}
			if len(via) >= maxRedirects {
				return errors.New("too many redirects")
			}
			return nil
		},
	}
	resp, err := client.Do(req)
	if err != nil {
		return Response{}, failed(method, rawURL, err)
	}
	defer resp.Body.Close()
	if resp.StatusCode < 200 || resp.StatusCode > 299 {
		return Response{}, errs.Unavailable(resp.StatusCode, nil,
			"%s %s returned HTTP %d", method, rawURL, resp.StatusCode)
	}
	body, err := io.ReadAll(resp.Body)
	if err != nil {
		return Response{}, failed(method, rawURL, err)
	}
	if !utf8.Valid(body) {
		return Response{}, errs.Unavailable(0, nil, "%s %s returned a body that is not UTF-8", method, rawURL)
	}
	return Response{Status: resp.StatusCode, Body: string(body)}, nil
}

func failed(method, rawURL string, err error) error {
	reason := err.Error()
	switch {
	case IsTimeout(err):
		reason = "timed out"
	default:
		// url.Error repeats the method and URL, which the message has already.
		var urlErr *url.Error
		if errors.As(err, &urlErr) {
			reason = urlErr.Err.Error()
		}
	}
	return errs.Unavailable(0, err, "%s %s failed: %s", method, rawURL, reason)
}
