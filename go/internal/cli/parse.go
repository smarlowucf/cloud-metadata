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
	"math"
	"regexp"
	"strconv"
	"strings"
	"time"

	"github.com/smarlowucf/cloud-metadata/go/internal/pycompat"
)

// The parser follows Python's argparse for the few things that scripts depend
// on: exit status 2 for bad usage, unique prefixes of long options
// ("--prov"), "--option=value", "--" to end the options, and values such as
// "-1" that look like negative numbers. Usage and help text have the same
// shape as argparse's, but are not guaranteed to match it word for word.

type command struct {
	name       string
	help       string
	provider   bool     // takes --provider
	document   bool     // takes --document
	param      bool     // takes --param, which can be repeated
	apiVersion bool     // takes --api-version
	formats    []string // takes --format with these values, if any
	positional string   // the name of its one positional argument, if any
}

var commands = []command{
	{name: "get", help: "print the value of a standard key, for example private-ipv4", provider: true, positional: "key", apiVersion: true, formats: allFormats},
	{name: "provider", help: "print the detected cloud provider"},
	{name: "keys", help: "print the standard keys the provider supports", provider: true, formats: allFormats},
	{name: "query", help: "evaluate a JMESPath expression against a metadata document", provider: true, document: true, positional: "expression", apiVersion: true, formats: valueFormats},
	{name: "raw", help: "print a metadata document without evaluating anything", provider: true, document: true, apiVersion: true, formats: valueFormats},
	{name: "fetch", help: "request one path of the metadata service and print the answer", provider: true, positional: "path", formats: allFormats},
	{name: "identity", help: "request a signed proof of identity, such as a token", provider: true, param: true, positional: "name", apiVersion: true, formats: allFormats},
	{name: "versions", help: "print the API versions that the metadata service lists", provider: true, formats: allFormats},
}

// The values of --format. query and raw print JSON values, so they have no xml.
var (
	allFormats   = []string{"text", "json", "xml"}
	valueFormats = []string{"text", "json"}
)

// joinOr is "a", "a or b" or "a, b or c".
func joinOr(items []string) string {
	if len(items) < 2 {
		return strings.Join(items, "")
	}
	return strings.Join(items[:len(items)-1], ", ") + " or " + items[len(items)-1]
}

const description = "Print instance metadata in the same way on every public cloud."

// parsed is a command line that parsed.
type parsed struct {
	command    command
	positional string
	timeout    time.Duration
	provider   *string
	document   *string
	params     []param
	apiVersion *string
	format     string
}

// param is one --param KEY=VALUE, in the order given.
type param struct{ name, value string }

// usageError is bad usage. output is set when the user asked for help or the
// version, which is not an error.
type usageError struct {
	usage   string // the usage line to show
	prog    string // the program name that reports the error
	message string
	output  string // if not empty, print this on stdout and exit 0
}

func (e *usageError) Error() string { return e.message }

func (c command) usageParts() (optionals, positionals []string) {
	optionals = []string{"[-h]", "[--timeout N]"}
	if c.provider {
		optionals = append(optionals, "[--provider P]")
	}
	if c.document {
		optionals = append(optionals, "[--document NAME]")
	}
	if c.param {
		optionals = append(optionals, "[--param KEY=VALUE]")
	}
	if c.apiVersion {
		optionals = append(optionals, "[--api-version V]")
	}
	if c.formats != nil {
		optionals = append(optionals, "[--format FORMAT]")
	}
	if c.positional != "" {
		positionals = []string{c.positional}
	}
	return optionals, positionals
}

func (c command) usage() string {
	optionals, positionals := c.usageParts()
	return formatUsage("cloud-metadata "+c.name, optionals, positionals, textWidth())
}

func topUsage() string {
	return formatUsage("cloud-metadata", []string{"[-h]", "[--version]"}, []string{"COMMAND ..."}, textWidth())
}

func topHelp() string {
	entries := []helpEntry{{invocation: "COMMAND", indent: 2}}
	for _, c := range commands {
		entries = append(entries, helpEntry{invocation: c.name, help: c.help, indent: 4})
	}
	sections := []helpSection{
		{"positional arguments", entries},
		{"options", []helpEntry{
			{invocation: "-h, --help", help: "show this help message and exit", indent: 2},
			{invocation: "--version", help: "show program's version number and exit", indent: 2},
		}},
	}
	return topUsage() + "\n\n" + strings.Join(wrapWords(description, textWidth()), "\n") + "\n\n" +
		formatSections(sections, textWidth())
}

func (c command) helpText() string {
	var sections []helpSection
	if c.positional != "" {
		help := map[string]string{
			"key":        "standard key, see the keys command",
			"expression": "JMESPath expression",
			"name":       "identity to request, for example token",
			"path":       "path to request, starting with /",
		}
		sections = append(sections, helpSection{"positional arguments", []helpEntry{{c.positional, help[c.positional], 2}}})
	}
	options := []helpEntry{
		{"-h, --help", "show this help message and exit", 2},
		{"--timeout N", "seconds to wait for each request (default: 2)", 2},
	}
	if c.provider {
		options = append(options, helpEntry{"--provider P", "provider name, instead of detecting it (default: detect)", 2})
	}
	if c.document {
		options = append(options, helpEntry{"--document NAME", "document to use (default: the provider's primary document)", 2})
	}
	if c.param {
		options = append(options, helpEntry{"--param KEY=VALUE", "request parameter, can be repeated", 2})
	}
	if c.apiVersion {
		options = append(options, helpEntry{"--api-version V", "API version of the metadata service (default: the provider's)", 2})
	}
	if c.formats != nil {
		options = append(options, helpEntry{"--format FORMAT", "output format: " + joinOr(c.formats) + " (default: text)", 2})
	}
	sections = append(sections, helpSection{"options", options})
	return c.usage() + "\n\n" + strings.Join(wrapWords(c.help, textWidth()), "\n") + "\n\n" +
		formatSections(sections, textWidth())
}

// topOptions are the long options that come before the command.
var topOptions = []option{{"--help", false}, {"--version", false}}

// option is a long option of a command.
type option struct {
	name      string
	takesArgs bool
}

func (c command) options() []option {
	options := []option{{"--help", false}, {"--timeout", true}}
	if c.provider {
		options = append(options, option{"--provider", true})
	}
	if c.document {
		options = append(options, option{"--document", true})
	}
	if c.param {
		options = append(options, option{"--param", true})
	}
	if c.apiVersion {
		options = append(options, option{"--api-version", true})
	}
	if c.formats != nil {
		options = append(options, option{"--format", true})
	}
	return options
}

var negativeNumber = regexp.MustCompile(`^-\d+$|^-\d*\.\d+$`)

// isOptionLike reports whether argparse would take arg for an option.
func isOptionLike(arg string) bool {
	return strings.HasPrefix(arg, "-") && arg != "-" && !negativeNumber.MatchString(arg)
}

// matchOption finds the long option that arg names, allowing a unique prefix.
func matchOption(options []option, arg string) (option, bool, string) {
	name, _, _ := strings.Cut(arg, "=")
	if !strings.HasPrefix(name, "--") || len(name) < 3 {
		return option{}, false, ""
	}
	var matches []option
	for _, o := range options {
		if o.name == name {
			return o, true, ""
		}
		if strings.HasPrefix(o.name, name) {
			matches = append(matches, o)
		}
	}
	switch len(matches) {
	case 1:
		return matches[0], true, ""
	case 0:
		return option{}, false, ""
	}
	names := make([]string, len(matches))
	for i, m := range matches {
		names[i] = m.name
	}
	return option{}, false, fmt.Sprintf("ambiguous option: %s could match %s", name, strings.Join(names, ", "))
}

var underscores = regexp.MustCompile(`(\d)_(\d)`)

// parseSeconds is the --timeout type: Python's float() that must be above 0.
func parseSeconds(text string) (time.Duration, bool) {
	cleaned := pycompat.Strip(text)
	for underscores.MatchString(cleaned) {
		cleaned = underscores.ReplaceAllString(cleaned, "$1$2")
	}
	lowered := strings.ToLower(strings.TrimLeft(cleaned, "+-"))
	if strings.HasPrefix(lowered, "0x") || strings.ContainsAny(cleaned, "_ ") {
		return 0, false // Go reads hexadecimal floats, and Python does not
	}
	seconds, err := strconv.ParseFloat(cleaned, 64)
	if err != nil && !math.IsInf(seconds, 0) { // out of range is infinity, as in Python
		return 0, false
	}
	if !(seconds > 0) {
		return 0, false
	}
	nanoseconds := seconds * float64(time.Second)
	switch {
	case nanoseconds >= math.MaxInt64:
		return time.Duration(math.MaxInt64), true
	case nanoseconds < 1:
		// A zero timeout would mean no timeout at all.
		return 1, true
	}
	return time.Duration(nanoseconds), true
}

func (c command) fail(format string, args ...any) *usageError {
	return &usageError{usage: c.usage(), prog: "cloud-metadata " + c.name, message: fmt.Sprintf(format, args...)}
}

func topFail(format string, args ...any) *usageError {
	return &usageError{usage: topUsage(), prog: "cloud-metadata", message: fmt.Sprintf(format, args...)}
}

// parse reads a command line, without the program name.
func parse(args []string) (*parsed, *usageError) {
	var extras []string
	rest := args
	// Options before the command: only --help and --version exist there.
	for len(rest) > 0 && isOptionLike(rest[0]) {
		if rest[0] == "-h" {
			return nil, &usageError{output: topHelp()}
		}
		if o, ok, _ := matchOption(topOptions, rest[0]); ok {
			if o.name == "--version" {
				return nil, &usageError{output: versionText()}
			}
			return nil, &usageError{output: topHelp()}
		}
		extras = append(extras, rest[0])
		rest = rest[1:]
	}
	if len(rest) == 0 {
		return nil, topFail("the following arguments are required: COMMAND")
	}
	var chosen *command
	for i := range commands {
		if commands[i].name == rest[0] {
			chosen = &commands[i]
		}
	}
	if chosen == nil {
		names := make([]string, len(commands))
		for i, c := range commands {
			names[i] = "'" + c.name + "'"
		}
		return nil, topFail("argument COMMAND: invalid choice: %s (choose from %s)", pycompat.Repr(rest[0]), strings.Join(names, ", "))
	}
	p, more, err := chosen.parse(rest[1:])
	if err != nil {
		return nil, err
	}
	if extras = append(extras, more...); len(extras) > 0 {
		return nil, topFail("unrecognized arguments: %s", strings.Join(extras, " "))
	}
	return p, nil
}

func (c command) parse(args []string) (*parsed, []string, *usageError) {
	p := &parsed{command: c, timeout: httpxDefaultTimeout, format: "text"}
	options := c.options()
	// extras are the arguments that nothing took, in the order they came.
	var extras []string
	filled := false
	positional := func(arg string) {
		if c.positional != "" && !filled {
			p.positional, filled = arg, true
			return
		}
		extras = append(extras, arg)
	}
	for i := 0; i < len(args); i++ {
		arg := args[i]
		switch {
		case arg == "--":
			if c.positional == "" {
				extras = append(extras, arg) // nothing takes it, and argparse reports it
			}
			for _, rest := range args[i+1:] {
				positional(rest)
			}
			i = len(args)
		case arg == "-h":
			return nil, nil, &usageError{output: c.helpText()}
		case !isOptionLike(arg):
			positional(arg)
		default:
			o, ok, ambiguous := matchOption(options, arg)
			if ambiguous != "" {
				return nil, nil, c.fail("%s", ambiguous)
			}
			if !ok {
				extras = append(extras, arg)
				continue
			}
			if o.name == "--help" {
				return nil, nil, &usageError{output: c.helpText()}
			}
			value, hasValue := "", false
			if _, v, found := strings.Cut(arg, "="); found {
				value, hasValue = v, true
			} else if i+1 < len(args) && !isOptionLike(args[i+1]) {
				i++
				value, hasValue = args[i], true
			}
			if !hasValue {
				return nil, nil, c.fail("argument %s: expected one argument", o.name)
			}
			switch o.name {
			case "--timeout":
				d, ok := parseSeconds(value)
				if !ok {
					return nil, nil, c.fail("argument --timeout: expected a number of seconds greater than 0, got %s", pycompat.Repr(value))
				}
				p.timeout = d
			case "--provider":
				p.provider = &value
			case "--document":
				p.document = &value
			case "--api-version":
				p.apiVersion = &value
			case "--format":
				if !contains(c.formats, value) {
					return nil, nil, c.fail("argument --format: expected %s, got %s", joinOr(c.formats), pycompat.Repr(value))
				}
				p.format = value
			case "--param":
				name, text, found := strings.Cut(value, "=")
				if !found || name == "" {
					return nil, nil, c.fail("argument --param: expected KEY=VALUE, got %s", pycompat.Repr(value))
				}
				p.params = append(p.params, param{name, text})
			}
		}
	}
	if c.positional != "" && !filled {
		return nil, nil, c.fail("the following arguments are required: %s", c.positional)
	}
	return p, extras, nil
}
