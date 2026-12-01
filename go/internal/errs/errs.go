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

// Package errs defines the errors that the cloud-metadata commands report.
//
// It mirrors the exception hierarchy of the Python package: a provider that
// cannot be detected, a key that has no value, a metadata service that fails,
// and bad input (Python's ValueError and KeyError).
package errs

import (
	"errors"
	"fmt"
)

// Kind says what went wrong. The CLI maps it to an exit code.
type Kind int

// The kinds of error.
const (
	// ProviderNotDetected: no provider matches, or the name is unknown.
	ProviderNotDetected Kind = iota + 1
	// KeyNotAvailable: the key is unmapped or has no value on this instance.
	KeyNotAvailable
	// MetadataUnavailable: the metadata service is unreachable, timed out or
	// returned an error.
	MetadataUnavailable
	// Usage: bad input, such as an invalid expression or an unknown document.
	Usage
)

// Error is an error with a Kind.
type Error struct {
	Kind Kind
	Msg  string
	// Status is the HTTP status the service answered with, or 0 if it did not
	// answer (unreachable or timed out).
	Status int
	// Cause is the underlying error, if any.
	Cause error
}

func (e *Error) Error() string { return e.Msg }

// Unwrap returns the underlying error.
func (e *Error) Unwrap() error { return e.Cause }

// New returns an Error of the given kind.
func New(kind Kind, format string, args ...any) *Error {
	return &Error{Kind: kind, Msg: fmt.Sprintf(format, args...)}
}

// Unavailable returns a MetadataUnavailable error. status is 0 if the service
// did not answer.
func Unavailable(status int, cause error, format string, args ...any) *Error {
	return &Error{
		Kind:   MetadataUnavailable,
		Msg:    fmt.Sprintf(format, args...),
		Status: status,
		Cause:  cause,
	}
}

// KindOf returns the Kind of err, or 0 if err is not an *Error.
func KindOf(err error) Kind {
	var e *Error
	if errors.As(err, &e) {
		return e.Kind
	}
	return 0
}

// Is reports whether err is an *Error of the given kind.
func Is(err error, kind Kind) bool { return KindOf(err) == kind }

// StatusOf returns the HTTP status carried by err, or 0.
func StatusOf(err error) int {
	var e *Error
	if errors.As(err, &e) {
		return e.Status
	}
	return 0
}
