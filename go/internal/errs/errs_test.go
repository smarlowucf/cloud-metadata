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

package errs

import (
	"errors"
	"fmt"
	"testing"
)

func TestNewHasKindAndMessage(t *testing.T) {
	err := New(KeyNotAvailable, "key %q is not available", "region")
	if err.Error() != `key "region" is not available` || err.Kind != KeyNotAvailable || err.Status != 0 {
		t.Errorf("got %+v", err)
	}
}

func TestUnavailableCarriesStatusAndCause(t *testing.T) {
	cause := errors.New("boom")
	err := Unavailable(404, cause, "GET %s returned HTTP %d", "/x", 404)
	if err.Kind != MetadataUnavailable || err.Status != 404 || !errors.Is(err, cause) {
		t.Errorf("got %+v", err)
	}
	if err.Error() != "GET /x returned HTTP 404" {
		t.Errorf("message %q", err.Error())
	}
}

func TestKindOfSeesThroughWrapping(t *testing.T) {
	inner := Unavailable(401, nil, "inner")
	wrapped := fmt.Errorf("context: %w", inner)
	if KindOf(wrapped) != MetadataUnavailable || !Is(wrapped, MetadataUnavailable) {
		t.Error("the kind is lost by wrapping")
	}
	if Is(wrapped, KeyNotAvailable) {
		t.Error("wrong kind")
	}
	if StatusOf(wrapped) != 401 {
		t.Errorf("StatusOf = %d", StatusOf(wrapped))
	}
}

func TestPlainErrorsHaveNoKind(t *testing.T) {
	plain := errors.New("plain")
	if KindOf(plain) != 0 || Is(plain, Usage) || StatusOf(plain) != 0 || KindOf(nil) != 0 {
		t.Error("a plain error has no kind and no status")
	}
}

// The outermost error decides, as for a Python exception: the aggregate "no
// service reachable" error has no status even though its cause might.
func TestStatusIsOfTheOutermostError(t *testing.T) {
	outer := Unavailable(0, Unavailable(500, nil, "inner"), "outer")
	if StatusOf(outer) != 0 {
		t.Errorf("StatusOf = %d, want 0", StatusOf(outer))
	}
}
