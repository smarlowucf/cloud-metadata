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

package pycompat

import (
	"bytes"
	"encoding/json"
	"fmt"
	"io"
	"math"
	"sort"
	"strconv"
	"strings"
)

// Object is a JSON object that keeps the order of its keys. Go maps do not,
// and Python's json module does.
type Object struct {
	Keys   []string
	Values map[string]any
}

// Set stores a value. A repeated key keeps its first position and takes the
// last value, like a Python dict built by json.loads.
func (o *Object) Set(key string, value any) {
	if _, ok := o.Values[key]; !ok {
		o.Keys = append(o.Keys, key)
	}
	o.Values[key] = value
}

// DecodeOrdered parses JSON, keeping the key order of every object and the
// text of every number. Objects become *Object, arrays []any, numbers
// json.Number, and strings, booleans and null their Go types.
func DecodeOrdered(body string) (any, error) {
	dec := json.NewDecoder(strings.NewReader(body))
	dec.UseNumber()
	value, err := decodeValue(dec)
	if err != nil {
		return nil, err
	}
	if _, err := dec.Token(); err != io.EOF {
		return nil, fmt.Errorf("extra data after the JSON value")
	}
	return value, nil
}

func decodeValue(dec *json.Decoder) (any, error) {
	tok, err := dec.Token()
	if err != nil {
		return nil, err
	}
	delim, ok := tok.(json.Delim)
	if !ok {
		return tok, nil
	}
	switch delim {
	case '{':
		obj := &Object{Values: map[string]any{}}
		for dec.More() {
			keyTok, err := dec.Token()
			if err != nil {
				return nil, err
			}
			value, err := decodeValue(dec)
			if err != nil {
				return nil, err
			}
			obj.Set(keyTok.(string), value)
		}
		_, err := dec.Token() // the closing brace
		return obj, err
	case '[':
		items := []any{}
		for dec.More() {
			value, err := decodeValue(dec)
			if err != nil {
				return nil, err
			}
			items = append(items, value)
		}
		_, err := dec.Token() // the closing bracket
		return items, err
	}
	return nil, fmt.Errorf("unexpected %q", delim)
}

// Encode is json.dumps(value) with ensure_ascii on. With indent it is
// json.dumps(value, indent=2); without, the separators are "," and ":".
//
// It accepts nil, bool, string, int, float64, json.Number, []any,
// map[string]any (keys sorted) and *Object (keys in order). A float64 with no
// fractional part is written as an integer, because Go's JSON decoder turns
// every number into a float64 and cannot say whether the source had a ".0".
func Encode(value any, indent bool) (string, error) {
	var b bytes.Buffer
	if err := encode(&b, value, indent, 0); err != nil {
		return "", err
	}
	return b.String(), nil
}

func newline(b *bytes.Buffer, indent bool, level int) {
	if indent {
		b.WriteByte('\n')
		b.WriteString(strings.Repeat("  ", level))
	}
}

func encode(b *bytes.Buffer, value any, indent bool, level int) error {
	switch v := value.(type) {
	case nil:
		b.WriteString("null")
	case bool:
		b.WriteString(strconv.FormatBool(v))
	case string:
		writeString(b, v)
	case int:
		b.WriteString(strconv.Itoa(v))
	case float64:
		b.WriteString(Float(v))
	case json.Number:
		b.WriteString(v.String())
	case []any:
		return encodeArray(b, v, indent, level)
	case map[string]any:
		keys := make([]string, 0, len(v))
		for key := range v {
			keys = append(keys, key)
		}
		sort.Strings(keys)
		return encodeObject(b, keys, v, indent, level)
	case *Object:
		return encodeObject(b, v.Keys, v.Values, indent, level)
	default:
		return fmt.Errorf("cannot encode %T as JSON", value)
	}
	return nil
}

func encodeArray(b *bytes.Buffer, items []any, indent bool, level int) error {
	if len(items) == 0 {
		b.WriteString("[]")
		return nil
	}
	b.WriteByte('[')
	for i, item := range items {
		if i > 0 {
			b.WriteByte(',')
		}
		newline(b, indent, level+1)
		if err := encode(b, item, indent, level+1); err != nil {
			return err
		}
	}
	newline(b, indent, level)
	b.WriteByte(']')
	return nil
}

func encodeObject(
	b *bytes.Buffer, keys []string, values map[string]any, indent bool, level int,
) error {
	if len(keys) == 0 {
		b.WriteString("{}")
		return nil
	}
	b.WriteByte('{')
	for i, key := range keys {
		if i > 0 {
			b.WriteByte(',')
		}
		newline(b, indent, level+1)
		writeString(b, key)
		b.WriteByte(':')
		if indent {
			b.WriteByte(' ')
		}
		if err := encode(b, values[key], indent, level+1); err != nil {
			return err
		}
	}
	newline(b, indent, level)
	b.WriteByte('}')
	return nil
}

// writeString writes a JSON string the way Python does with ensure_ascii:
// everything outside U+0020 to U+007E is escaped.
func writeString(b *bytes.Buffer, s string) {
	b.WriteByte('"')
	for _, r := range s {
		switch {
		case r == '"':
			b.WriteString(`\"`)
		case r == '\\':
			b.WriteString(`\\`)
		case r == '\n':
			b.WriteString(`\n`)
		case r == '\r':
			b.WriteString(`\r`)
		case r == '\t':
			b.WriteString(`\t`)
		case r == '\b':
			b.WriteString(`\b`)
		case r == '\f':
			b.WriteString(`\f`)
		case r >= 0x20 && r <= 0x7e:
			b.WriteRune(r)
		case r > 0xffff:
			r -= 0x10000
			fmt.Fprintf(b, `\u%04x\u%04x`, 0xd800+(r>>10), 0xdc00+(r&0x3ff))
		default:
			fmt.Fprintf(b, `\u%04x`, r)
		}
	}
	b.WriteByte('"')
}

// Float formats f like Python's repr(float), except that a value with no
// fractional part below 1e16 has no ".0" (see Encode).
func Float(f float64) string {
	switch {
	case math.IsNaN(f):
		return "NaN"
	case math.IsInf(f, 1):
		return "Infinity"
	case math.IsInf(f, -1):
		return "-Infinity"
	case f == math.Trunc(f) && math.Abs(f) < 1e16:
		return strconv.FormatInt(int64(f), 10)
	}
	// Shortest digits that round-trip, as d.ddde±XX.
	text := strconv.FormatFloat(f, 'e', -1, 64)
	sign := ""
	if text[0] == '-' {
		sign, text = "-", text[1:]
	}
	mantissa, expText, _ := strings.Cut(text, "e")
	exp, _ := strconv.Atoi(expText)
	digits := strings.Replace(mantissa, ".", "", 1)
	// Python writes an exponent when it is below -4 or at least 16.
	if exp < -4 || exp >= 16 {
		out := digits[:1]
		if len(digits) > 1 {
			out += "." + digits[1:]
		}
		expSign := "+"
		if exp < 0 {
			expSign, exp = "-", -exp
		}
		return fmt.Sprintf("%s%se%s%02d", sign, out, expSign, exp)
	}
	if exp < 0 {
		return sign + "0." + strings.Repeat("0", -exp-1) + digits
	}
	// Here f has a fractional part (whole numbers below 1e16 were handled
	// above), so there are more digits than the integer part needs.
	return sign + digits[:exp+1] + "." + digits[exp+1:]
}
