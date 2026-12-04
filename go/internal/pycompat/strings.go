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

// Package pycompat reproduces the few Python behaviours that the output of
// cloud-metadata depends on, where Go's standard library differs: whitespace
// stripping, repr of strings, URL quoting, path templates and JSON output.
package pycompat

import (
	"fmt"
	"strings"
	"unicode"
)

// IsSpace reports whether r is white space for Python's str.isspace. That is
// unicode.IsSpace plus the separators U+001C to U+001F.
func IsSpace(r rune) bool {
	return unicode.IsSpace(r) || (r >= 0x1c && r <= 0x1f)
}

// Strip is Python's str.strip().
func Strip(s string) string { return strings.TrimFunc(s, IsSpace) }

// Repr is Python's repr() for a string: single quotes unless the text has a
// single quote and no double quote. Characters that are not printable are
// escaped.
func Repr(s string) string {
	quote := byte('\'')
	if strings.Contains(s, "'") && !strings.Contains(s, `"`) {
		quote = '"'
	}
	var b strings.Builder
	b.WriteByte(quote)
	for _, r := range s {
		switch {
		case r == rune(quote) || r == '\\':
			b.WriteByte('\\')
			b.WriteRune(r)
		case r == '\n':
			b.WriteString(`\n`)
		case r == '\r':
			b.WriteString(`\r`)
		case r == '\t':
			b.WriteString(`\t`)
		case unicode.IsPrint(r):
			b.WriteRune(r)
		case r < 0x100:
			fmt.Fprintf(&b, `\x%02x`, r)
		case r < 0x10000:
			fmt.Fprintf(&b, `\u%04x`, r)
		default:
			fmt.Fprintf(&b, `\U%08x`, r)
		}
	}
	b.WriteByte(quote)
	return b.String()
}

// QuotePath is urllib.parse.quote(s, safe=":"). Letters, digits and "_.-~:"
// stay as they are and every other byte becomes %XX. A value from a metadata
// service goes through this before it is put into a path, so it cannot add a
// path segment or a query.
func QuotePath(s string) string { return quote(s, ":") }

// QuoteQuery is urllib.parse.quote(s, safe=""), which is what
// urllib.parse.urlencode(..., quote_via=quote) applies to each name and value
// of a query string. Only letters, digits and "_.-~" stay as they are.
func QuoteQuery(s string) string { return quote(s, "") }

func quote(s, safe string) string {
	const hex = "0123456789ABCDEF"
	var b strings.Builder
	for i := 0; i < len(s); i++ {
		c := s[i]
		switch {
		case c >= 'a' && c <= 'z', c >= 'A' && c <= 'Z', c >= '0' && c <= '9',
			c == '_', c == '.', c == '-', c == '~', strings.IndexByte(safe, c) >= 0:
			b.WriteByte(c)
		default:
			b.WriteByte('%')
			b.WriteByte(hex[c>>4])
			b.WriteByte(hex[c&15])
		}
	}
	return b.String()
}

// Placeholders returns the names of the {name} fields in a path template, in
// order. "{{" and "}}" are literal braces. It returns an error for a template
// that Python's str.format would also reject: an unmatched brace.
func Placeholders(template string) ([]string, error) {
	var names []string
	err := walkTemplate(template, func(name string) { names = append(names, name) }, nil)
	return names, err
}

// Format fills a path template. Every placeholder must have a value.
func Format(template string, values map[string]string) (string, error) {
	var b strings.Builder
	var missing string
	err := walkTemplate(template, func(name string) {
		value, ok := values[name]
		if !ok && missing == "" {
			missing = name
		}
		b.WriteString(value)
	}, &b)
	if err != nil {
		return "", err
	}
	if missing != "" {
		return "", fmt.Errorf("no value for placeholder %s", Repr(missing))
	}
	return b.String(), nil
}

// walkTemplate calls field for each {name}. If literal is not nil, it receives
// the literal text in between, with doubled braces unescaped.
func walkTemplate(template string, field func(string), literal *strings.Builder) error {
	for i := 0; i < len(template); i++ {
		c := template[i]
		switch {
		case c == '{' && i+1 < len(template) && template[i+1] == '{':
			if literal != nil {
				literal.WriteByte('{')
			}
			i++
		case c == '}' && i+1 < len(template) && template[i+1] == '}':
			if literal != nil {
				literal.WriteByte('}')
			}
			i++
		case c == '{':
			end := strings.IndexByte(template[i:], '}')
			if end < 0 {
				return fmt.Errorf("expected '}' before end of string")
			}
			field(template[i+1 : i+end])
			i += end
		case c == '}':
			return fmt.Errorf("single '}' encountered in format string")
		default:
			if literal != nil {
				literal.WriteByte(c)
			}
		}
	}
	return nil
}
