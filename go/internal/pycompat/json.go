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
	"reflect"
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

// maxSafeInteger is the largest integer that a float64 holds exactly.
const maxSafeInteger = 1 << 53

// Orders records the key order of decoded objects, by the identity of their
// maps. A Go map has no order, and the JMESPath library hands back the very
// maps it was given when an expression selects part of a document, so a
// selected object can still be written in the order of the document.
type Orders map[uintptr][]string

func identity(m map[string]any) uintptr { return reflect.ValueOf(m).Pointer() }

// Record notes the key order of an object that an expression built, so that
// it is written in that order. It does nothing on a nil Orders.
func (o Orders) Record(m map[string]any, keys []string) {
	if o != nil {
		o[identity(m)] = keys
	}
}

// Keys returns the keys of m in document order, or sorted if m was not part of
// the decoded document (an expression built it).
func (o Orders) Keys(m map[string]any) []string {
	if keys, ok := o[identity(m)]; ok {
		return keys
	}
	keys := make([]string, 0, len(m))
	for key := range m {
		keys = append(keys, key)
	}
	sort.Strings(keys)
	return keys
}

// DecodeJSON parses JSON into the values the JMESPath library works on:
// map[string]any, []any, string, bool, nil and float64 for numbers. Orders has
// the key order of every object in the result.
//
// Python keeps integers exact, and a float64 does not: the ID of a Google
// instance has 19 digits, so it would be printed wrong. An integer beyond
// 2^53 therefore stays a json.Number, which Encode writes as it was read.
// Expressions that only select it, such as "id", work as before; arithmetic on
// it does not.
func DecodeJSON(body string) (any, Orders, error) {
	ordered, err := DecodeOrdered(body)
	if err != nil {
		return nil, nil, err
	}
	orders := Orders{}
	return convert(ordered, orders), orders, nil
}

func convert(value any, orders Orders) any {
	switch v := value.(type) {
	case *Object:
		m := make(map[string]any, len(v.Keys))
		for _, key := range v.Keys {
			m[key] = convert(v.Values[key], orders)
		}
		orders[identity(m)] = v.Keys
		return m
	case []any:
		for i, item := range v {
			v[i] = convert(item, orders)
		}
	case json.Number:
		text := v.String()
		if n, err := strconv.ParseInt(text, 10, 64); err == nil {
			if n > maxSafeInteger || n < -maxSafeInteger {
				return v
			}
			return float64(n)
		}
		if !strings.ContainsAny(text, ".eE") {
			return v // an integer that does not fit in 64 bits
		}
		f, _ := strconv.ParseFloat(text, 64) // out of range gives +-Inf, like Python
		return f
	}
	return value
}

// Encode is EncodeWith without orders.
func Encode(value any, indent bool) (string, error) { return EncodeWith(value, nil, indent) }

// EncodeWith is json.dumps(value) with ensure_ascii on. With indent it is
// json.dumps(value, indent=2); without, the separators are "," and ":".
//
// It accepts nil, bool, string, int, float64, json.Number, []any,
// map[string]any (keys in the order of orders, or sorted if it does not know
// the map) and *Object (keys in order). A float64 with no
// fractional part is written as an integer, because Go's JSON decoder turns
// every number into a float64 and cannot say whether the source had a ".0".
func EncodeWith(value any, orders Orders, indent bool) (string, error) {
	e := encoder{indent: indent, orders: orders}
	if err := e.encode(value, 0); err != nil {
		return "", err
	}
	return e.buf.String(), nil
}

type encoder struct {
	buf    bytes.Buffer
	indent bool
	orders Orders
}

func (e *encoder) newline(level int) {
	if e.indent {
		e.buf.WriteByte('\n')
		e.buf.WriteString(strings.Repeat("  ", level))
	}
}

func (e *encoder) encode(value any, level int) error {
	switch v := value.(type) {
	case nil:
		e.buf.WriteString("null")
	case bool:
		e.buf.WriteString(strconv.FormatBool(v))
	case string:
		writeString(&e.buf, v)
	case int:
		e.buf.WriteString(strconv.Itoa(v))
	case float64:
		e.buf.WriteString(Float(v))
	case json.Number:
		e.buf.WriteString(numberText(v))
	case []any:
		return e.array(v, level)
	case map[string]any:
		return e.object(e.orders.Keys(v), v, level)
	case *Object:
		return e.object(v.Keys, v.Values, level)
	default:
		return fmt.Errorf("cannot encode %T as JSON", value)
	}
	return nil
}

func (e *encoder) array(items []any, level int) error {
	if len(items) == 0 {
		e.buf.WriteString("[]")
		return nil
	}
	e.buf.WriteByte('[')
	for i, item := range items {
		if i > 0 {
			e.buf.WriteByte(',')
		}
		e.newline(level + 1)
		if err := e.encode(item, level+1); err != nil {
			return err
		}
	}
	e.newline(level)
	e.buf.WriteByte(']')
	return nil
}

func (e *encoder) object(keys []string, values map[string]any, level int) error {
	if len(keys) == 0 {
		e.buf.WriteString("{}")
		return nil
	}
	e.buf.WriteByte('{')
	for i, key := range keys {
		if i > 0 {
			e.buf.WriteByte(',')
		}
		e.newline(level + 1)
		writeString(&e.buf, key)
		e.buf.WriteByte(':')
		if e.indent {
			e.buf.WriteByte(' ')
		}
		if err := e.encode(values[key], level+1); err != nil {
			return err
		}
	}
	e.newline(level)
	e.buf.WriteByte('}')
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

// numberText writes a number that was read from JSON the way Python writes
// it: an integer exactly, however large, and a number with a fraction or an
// exponent as the float it is, so "1.50" is 1.5 and "1e3" is 1000.0.
func numberText(n json.Number) string {
	text := n.String()
	if strings.ContainsAny(text, ".eE") {
		f, _ := strconv.ParseFloat(text, 64) // out of range gives +-Inf, like Python
		return FloatRepr(f)
	}
	if strings.Trim(text, "-0") == "" {
		return "0" // Python reads -0 as the integer 0
	}
	return text
}

// Float formats f like Python's repr(float), except that a value with no
// fractional part below 1e16 has no ".0" (see Encode).
func Float(f float64) string {
	if f == math.Trunc(f) && math.Abs(f) < 1e16 {
		return strconv.FormatInt(int64(f), 10)
	}
	return FloatRepr(f)
}

// FloatRepr is Python's repr(float), written as json.dumps does for NaN and
// the infinities.
func FloatRepr(f float64) string {
	switch {
	case math.IsNaN(f):
		return "NaN"
	case math.IsInf(f, 1):
		return "Infinity"
	case math.IsInf(f, -1):
		return "-Infinity"
	case f == math.Trunc(f) && math.Abs(f) < 1e16:
		if f == 0 && math.Signbit(f) {
			return "-0.0"
		}
		return strconv.FormatInt(int64(f), 10) + ".0"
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
