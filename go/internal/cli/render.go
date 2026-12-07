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

package cli

import (
	"fmt"
	"regexp"
	"strings"

	"github.com/smarlowucf/cloud-metadata/go/internal/errs"
	"github.com/smarlowucf/cloud-metadata/go/internal/pycompat"
)

// This is the port of src/cloud_metadata/formatting.py.

// pair is a name and its value.
type pair struct{ name, value string }

// xmlName matches the names that XML allows, without a colon and without
// non-ASCII letters.
var xmlName = regexp.MustCompile(`^[A-Za-z_][A-Za-z0-9._-]*$`)

var xmlEscaper = strings.NewReplacer("&", "&amp;", "<", "&lt;", ">", "&gt;")

func xmlElement(name, value string) (string, error) {
	if !xmlName.MatchString(name) {
		return "", errs.New(errs.Usage, "%s cannot be the name of an XML element", pycompat.Repr(name))
	}
	return "<" + name + ">" + xmlEscaper.Replace(value) + "</" + name + ">", nil
}

func quoteJSON(text string) (string, error) { return pycompat.Encode(text, false) }

// render writes name and value pairs as text, JSON or XML, without a final
// newline. Text is the bare values. JSON is an object indented by two spaces,
// and XML is one element per line, with & < > escaped.
func render(pairs []pair, format string) (string, error) {
	switch format {
	case "text":
		values := make([]string, len(pairs))
		for i, p := range pairs {
			values[i] = p.value
		}
		return strings.Join(values, "\n"), nil
	case "xml":
		lines := make([]string, len(pairs))
		for i, p := range pairs {
			line, err := xmlElement(p.name, p.value)
			if err != nil {
				return "", err
			}
			lines[i] = line
		}
		return strings.Join(lines, "\n"), nil
	case "json":
		if len(pairs) == 0 {
			return "{}", nil
		}
		lines := make([]string, len(pairs))
		for i, p := range pairs {
			name, err := quoteJSON(p.name)
			if err != nil {
				return "", err
			}
			value, err := quoteJSON(p.value)
			if err != nil {
				return "", err
			}
			lines[i] = "  " + name + ": " + value
		}
		return "{\n" + strings.Join(lines, ",\n") + "\n}", nil
	}
	return "", fmt.Errorf("unknown format %q", format)
}

// renderList writes values as text, JSON or XML, without a final newline.
func renderList(values []string, format, name string) (string, error) {
	switch format {
	case "text":
		return strings.Join(values, "\n"), nil
	case "xml":
		pairs := make([]pair, len(values))
		for i, v := range values {
			pairs[i] = pair{name, v}
		}
		return render(pairs, "xml")
	case "json":
		if len(values) == 0 {
			return "[]", nil
		}
		lines := make([]string, len(values))
		for i, v := range values {
			quoted, err := quoteJSON(v)
			if err != nil {
				return "", err
			}
			lines[i] = "  " + quoted
		}
		return "[\n" + strings.Join(lines, ",\n") + "\n]", nil
	}
	return "", fmt.Errorf("unknown format %q", format)
}

func contains(list []string, value string) bool {
	for _, item := range list {
		if item == value {
			return true
		}
	}
	return false
}
