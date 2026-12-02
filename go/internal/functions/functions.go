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

// Package functions adds the custom JMESPath functions that provider
// expressions use, and evaluates expressions with them.
//
// JMESPath has no string splitting, so a few cloud responses need helpers:
// Google reports machine types and zones as full resource paths, and reports
// one IPv6 list for internal and external addresses together. These are the
// only non-data extension point for provider expressions. They behave like
// the helpers in src/cloud_metadata/functions.py, and the tests compare them
// with that implementation. A few of the library's own functions are replaced
// to keep Python's key order and exact large integers; see the comment before
// objectFunc.
package functions

import (
	"encoding/json"
	"fmt"
	"net/netip"
	"regexp"
	"strings"

	jmespath "github.com/jmespath-community/go-jmespath"
	jpfunctions "github.com/jmespath-community/go-jmespath/pkg/functions"

	"github.com/smarlowucf/cloud-metadata/go/internal/errs"
	"github.com/smarlowucf/cloud-metadata/go/internal/pycompat"
)

// Python's "$" also matches before one trailing newline, and re.sub keeps that
// newline.
var zoneSuffix = regexp.MustCompile(`-[a-z](\n?)\z`)

var (
	ipv6Private = netip.MustParsePrefix("fc00::/7")
	ipv6Public  = netip.MustParsePrefix("2000::/3")
)

// Basename returns the last "/" separated segment of path. A trailing "/" is
// ignored.
func Basename(path string) string {
	path = strings.TrimRight(path, "/")
	if i := strings.LastIndex(path, "/"); i >= 0 {
		return path[i+1:]
	}
	return path
}

// StripZoneSuffix removes the trailing zone letter: "us-central1-a" becomes
// "us-central1". A value without a zone letter is returned unchanged.
func StripZoneSuffix(zone string) string {
	return zoneSuffix.ReplaceAllString(zone, "$1")
}

// isSeparator matches what Python's re.compile(r"""[\s,\[\]"']+""") splits on.
func isSeparator(r rune) bool {
	return pycompat.IsSpace(r) || r == ',' || r == '[' || r == ']' || r == '"' || r == '\''
}

// isIPv6 mirrors ipaddress.IPv6Address. netip also accepts a second "%" in the
// scope id, which Python rejects.
func isIPv6(text string) bool {
	addr, err := netip.ParseAddr(text)
	return err == nil && addr.Is6() && strings.Count(text, "%") <= 1
}

// ipv6Addresses returns every IPv6 address in value, without prefix lengths.
// value is an address, a range such as "fd20:1::/96", a list of those, or text
// that holds them with brackets, quotes or commas around them. Anything that
// is not an IPv6 address is skipped.
func ipv6Addresses(value any) []string {
	switch v := value.(type) {
	case string:
		var found []string
		for _, token := range strings.FieldsFunc(v, isSeparator) {
			text, _, _ := strings.Cut(token, "/")
			if isIPv6(text) {
				found = append(found, text)
			}
		}
		return found
	case []any:
		var found []string
		for _, item := range v {
			found = append(found, ipv6Addresses(item)...)
		}
		return found
	}
	return nil
}

// firstIn returns the first IPv6 address in value that is inside network, or
// the first address of any kind if network is nil. The result is nil if there
// is none.
func firstIn(value any, network *netip.Prefix) any {
	for _, text := range ipv6Addresses(value) {
		if network == nil {
			return text
		}
		addr, _ := netip.ParseAddr(text)
		// Python ignores the scope id, and Prefix.Contains does not.
		if network.Contains(addr.WithZone("")) {
			return text
		}
	}
	return nil
}

// FirstIPv6 returns the first IPv6 address in value, whatever its scope.
// Brackets, quotes, commas and prefix lengths are ignored, so a bare
// "[2408::1]" works as well as a JSON list. The result is nil if there is none.
func FirstIPv6(value any) any { return firstIn(value, nil) }

// IPv6Private returns the first private (unique local, fc00::/7) IPv6 address
// in value, or nil.
func IPv6Private(value any) any { return firstIn(value, &ipv6Private) }

// IPv6Public returns the first public (global unicast, 2000::/3) IPv6 address
// in value, or nil.
func IPv6Public(value any) any { return firstIn(value, &ipv6Public) }

// ImageURN returns the publisher:offer:sku:version URN of an Azure Marketplace
// image, from the instance's imageReference object. The version is
// exactVersion if that is set, otherwise version. It returns nil if any part
// is absent, empty or not a string.
func ImageURN(reference map[string]any) any {
	text := func(fields ...string) (string, bool) {
		for _, field := range fields {
			if value, ok := reference[field].(string); ok && pycompat.Strip(value) != "" {
				return pycompat.Strip(value), true
			}
		}
		return "", false
	}
	var parts []string
	for _, fields := range [][]string{{"publisher"}, {"offer"}, {"sku"}, {"exactVersion", "version"}} {
		part, ok := text(fields...)
		if !ok {
			return nil
		}
		parts = append(parts, part)
	}
	return strings.Join(parts, ":")
}

func imageURNFunc() jpfunctions.FunctionEntry {
	return jpfunctions.FunctionEntry{
		Name:      "image_urn",
		Arguments: []jpfunctions.ArgSpec{{Types: []jpfunctions.JpType{jpfunctions.JpAny}}},
		Handler: func(args []any) (any, error) {
			switch v := args[0].(type) {
			case nil:
				return nil, nil
			case map[string]any:
				return ImageURN(v), nil
			}
			return nil, fmt.Errorf("invalid type for image_urn: %v, expected object or null", args[0])
		},
	}
}

// The library has no null argument type, so each function takes any value and
// checks for itself. A null is allowed and returns null, like the Python
// signatures that accept "null".

func stringFunc(name string, fn func(string) string) jpfunctions.FunctionEntry {
	return jpfunctions.FunctionEntry{
		Name:      name,
		Arguments: []jpfunctions.ArgSpec{{Types: []jpfunctions.JpType{jpfunctions.JpAny}}},
		Handler: func(args []any) (any, error) {
			switch v := args[0].(type) {
			case nil:
				return nil, nil
			case string:
				return fn(v), nil
			}
			return nil, fmt.Errorf("invalid type for %s: %v, expected string or null", name, args[0])
		},
	}
}

func addressFunc(name string, fn func(any) any) jpfunctions.FunctionEntry {
	return jpfunctions.FunctionEntry{
		Name:      name,
		Arguments: []jpfunctions.ArgSpec{{Types: []jpfunctions.JpType{jpfunctions.JpAny}}},
		Handler: func(args []any) (any, error) {
			switch args[0].(type) {
			case nil, string, []any:
				return fn(args[0]), nil
			}
			return nil, fmt.Errorf("invalid type for %s: %v, expected array, string or null", name, args[0])
		},
	}
}

// The functions below replace library functions of the same name. They are
// added after the library's own, so they win.
//
// keys and values: the library ranges over a Go map, so its keys come in a
// different order on every run. These use the order of the document, and
// sorted order for an object that an expression built.
//
// merge and to_string keep the order of the document, as Python does.
//
// type and to_number accept an integer beyond 2^53, which DecodeJSON keeps as
// a json.Number so that it prints exactly.

func objectFunc(
	name string, orders pycompat.Orders, pick func(key string, object map[string]any) any,
) jpfunctions.FunctionEntry {
	return jpfunctions.FunctionEntry{
		Name:      name,
		Arguments: []jpfunctions.ArgSpec{{Types: []jpfunctions.JpType{jpfunctions.JpObject}}},
		Handler: func(args []any) (any, error) {
			object := args[0].(map[string]any)
			keys := orders.Keys(object)
			picked := make([]any, 0, len(keys))
			for _, key := range keys {
				picked = append(picked, pick(key, object))
			}
			return picked, nil
		},
	}
}

// mergeFunc is merge with Python's key order: the keys of the first object in
// its order, then the new keys of each later object.
func mergeFunc(orders pycompat.Orders) jpfunctions.FunctionEntry {
	return jpfunctions.FunctionEntry{
		Name: "merge",
		Arguments: []jpfunctions.ArgSpec{
			{Types: []jpfunctions.JpType{jpfunctions.JpObject}, Variadic: true},
		},
		Handler: func(args []any) (any, error) {
			merged := map[string]any{}
			var keys []string
			for _, arg := range args {
				object := arg.(map[string]any)
				for _, key := range orders.Keys(object) {
					if _, seen := merged[key]; !seen {
						keys = append(keys, key)
					}
					merged[key] = object[key]
				}
			}
			orders.Record(merged, keys)
			return merged, nil
		},
	}
}

func toStringFunc(orders pycompat.Orders) jpfunctions.FunctionEntry {
	return jpfunctions.FunctionEntry{
		Name:      "to_string",
		Arguments: []jpfunctions.ArgSpec{{Types: []jpfunctions.JpType{jpfunctions.JpAny}}},
		Handler: func(args []any) (any, error) {
			if text, ok := args[0].(string); ok {
				return text, nil
			}
			return pycompat.EncodeWith(args[0], orders, false)
		},
	}
}

// bigNumberFunc wraps a library function so that it handles a json.Number.
func bigNumberFunc(name string, handle func(json.Number) any) jpfunctions.FunctionEntry {
	for _, entry := range jpfunctions.GetDefaultFunctions() {
		if entry.Name != name {
			continue
		}
		library := entry.Handler
		entry.Handler = func(args []any) (any, error) {
			if number, ok := args[0].(json.Number); ok {
				return handle(number), nil
			}
			return library(args)
		}
		return entry
	}
	panic("the JMESPath library has no function " + name)
}

// Entries returns the custom functions for the JMESPath library. orders is the
// key order of the document that the expression will run on, from DecodeJSON.
func Entries(orders pycompat.Orders) []jpfunctions.FunctionEntry {
	return []jpfunctions.FunctionEntry{
		objectFunc("keys", orders, func(key string, _ map[string]any) any { return key }),
		objectFunc("values", orders, func(key string, object map[string]any) any { return object[key] }),
		mergeFunc(orders),
		toStringFunc(orders),
		bigNumberFunc("type", func(json.Number) any { return "number" }),
		bigNumberFunc("to_number", func(n json.Number) any { return n }),
		stringFunc("basename", Basename),
		stringFunc("strip_zone_suffix", StripZoneSuffix),
		addressFunc("first_ipv6", FirstIPv6),
		addressFunc("ipv6_private", IPv6Private),
		addressFunc("ipv6_public", IPv6Public),
		imageURNFunc(),
	}
}

// Search evaluates a JMESPath expression with the custom functions. Any
// problem with the expression, from a syntax error to a wrong argument type,
// is a Usage error. orders is from DecodeJSON, and may be nil.
func Search(expression string, data any, orders pycompat.Orders) (any, error) {
	result, err := jmespath.Search(expression, data, Entries(orders)...)
	if err != nil {
		return nil, errs.New(errs.Usage, "invalid expression %s: %v", pycompat.Repr(expression), err)
	}
	return result, nil
}

// Compile checks that an expression parses with the custom functions, without
// evaluating it.
func Compile(expression string) error {
	if _, err := jmespath.Compile(expression, Entries(nil)...); err != nil {
		return errs.New(errs.Usage, "invalid expression %s: %v", pycompat.Repr(expression), err)
	}
	return nil
}
