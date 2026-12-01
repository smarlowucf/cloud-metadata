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
	"os"
	"strconv"
	"strings"
)

// The formatting below is argparse's: usage lines wrap at the terminal width
// and the help text lines up in one column. It matters because the usage line
// is part of every error message.

const (
	defaultColumns  = 80
	maxHelpPosition = 24
)

// terminalColumns is shutil.get_terminal_size().columns: the COLUMNS variable,
// then the size of the terminal on stdout, then 80.
func terminalColumns() int {
	if text := os.Getenv("COLUMNS"); text != "" {
		if columns, err := strconv.Atoi(text); err == nil && columns > 0 {
			return columns
		}
	}
	if columns := stdoutColumns(); columns > 0 {
		return columns
	}
	return defaultColumns
}

// textWidth is the width argparse formats to: two columns short of the terminal.
func textWidth() int { return max(terminalColumns()-2, 11) }

// usageLines is argparse's get_lines: it packs parts into lines no wider than
// width. A prefix means the first line starts after it.
func usageLines(parts []string, indent, prefix string, width int) []string {
	var lines, line []string
	lineLen := len(indent) - 1
	if prefix != "" {
		lineLen = len(prefix) - 1
	}
	for _, part := range parts {
		if lineLen+1+len(part) > width && len(line) > 0 {
			lines = append(lines, indent+strings.Join(line, " "))
			line, lineLen = nil, len(indent)-1
		}
		line = append(line, part)
		lineLen += len(part) + 1
	}
	if len(line) > 0 {
		lines = append(lines, indent+strings.Join(line, " "))
	}
	if prefix != "" && len(lines) > 0 {
		lines[0] = lines[0][len(indent):]
	}
	return lines
}

// formatUsage is the "usage:" line of a parser, wrapped like argparse does.
func formatUsage(prog string, optionals, positionals []string, width int) string {
	const prefix = "usage: "
	all := append(append([]string{prog}, optionals...), positionals...)
	if len(prefix)+len(strings.Join(all, " ")) <= width {
		return prefix + strings.Join(all, " ")
	}
	var lines []string
	if float64(len(prefix)+len(prog)) > 0.75*float64(width) {
		// A long program name goes on a line of its own.
		indent := strings.Repeat(" ", len(prefix))
		lines = usageLines(append(append([]string(nil), optionals...), positionals...), indent, "", width)
		if len(lines) > 1 {
			lines = append(usageLines(optionals, indent, "", width), usageLines(positionals, indent, "", width)...)
		}
		lines = append([]string{prog}, lines...)
		return prefix + strings.Join(lines, "\n")
	}
	indent := strings.Repeat(" ", len(prefix)+len(prog)+1)
	switch {
	case len(optionals) > 0:
		lines = usageLines(append([]string{prog}, optionals...), indent, prefix, width)
		lines = append(lines, usageLines(positionals, indent, "", width)...)
	case len(positionals) > 0:
		lines = usageLines(append([]string{prog}, positionals...), indent, prefix, width)
	default:
		lines = []string{prog}
	}
	return prefix + strings.Join(lines, "\n")
}

// hyphenChunks splits a word after a hyphen that sits between letters, which
// is where textwrap allows a line to break.
func hyphenChunks(word string) []string {
	var chunks []string
	start := 0
	for i := 1; i+1 < len(word); i++ {
		if word[i] == '-' && isLetter(word[i-1]) && isLetter(word[i+1]) {
			chunks = append(chunks, word[start:i+1])
			start = i + 1
		}
	}
	return append(chunks, word[start:])
}

func isLetter(c byte) bool { return (c >= 'a' && c <= 'z') || (c >= 'A' && c <= 'Z') }

// wrapWords is textwrap.wrap for text without words longer than a line.
func wrapWords(text string, width int) []string {
	var lines []string
	line := ""
	for _, word := range strings.Fields(text) {
		for i, chunk := range hyphenChunks(word) {
			add := chunk
			if i == 0 && line != "" {
				add = " " + chunk
			}
			if len(line)+len(add) > width && line != "" {
				lines = append(lines, line)
				line = chunk
				continue
			}
			line += add
		}
	}
	if line != "" {
		lines = append(lines, line)
	}
	return lines
}

// helpEntry is one line of a help section. A heading has no help text and the
// entries below it are indented one more level.
type helpEntry struct {
	invocation string
	help       string
	indent     int
}

type helpSection struct {
	title   string
	entries []helpEntry
}

// formatSections lays out help sections the way argparse does: the help text
// of every entry starts in the same column, and moves to the line below for an
// invocation that is too long for it.
func formatSections(sections []helpSection, width int) string {
	longest := 0
	for _, section := range sections {
		for _, entry := range section.entries {
			longest = max(longest, len(entry.invocation)+entry.indent)
		}
	}
	// On a narrow terminal the help column moves left, as in argparse.
	helpPosition := min(longest+2, min(maxHelpPosition, max(width-20, 4)))
	helpWidth := max(width-helpPosition, 11)
	var out []string
	for _, section := range sections {
		out = append(out, section.title+":")
		for _, entry := range section.entries {
			pad := strings.Repeat(" ", entry.indent)
			actionWidth := helpPosition - entry.indent - 2
			helpLines := wrapWords(entry.help, helpWidth)
			switch {
			case len(helpLines) == 0:
				out = append(out, pad+entry.invocation)
				continue
			case len(entry.invocation) <= actionWidth:
				out = append(out, pad+entry.invocation+strings.Repeat(" ", actionWidth-len(entry.invocation)+2)+helpLines[0])
				helpLines = helpLines[1:]
			default:
				out = append(out, pad+entry.invocation)
			}
			for _, line := range helpLines {
				out = append(out, strings.Repeat(" ", helpPosition)+line)
			}
		}
		out = append(out, "")
	}
	return strings.Join(out, "\n")
}
