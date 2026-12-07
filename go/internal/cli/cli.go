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

// Package cli is the cloud-metadata command line tool.
//
// Values are written to stdout on their own, so the output works in shell
// substitution. Messages go to stderr.
package cli

import (
	"fmt"
	"io"
	"os"
	"time"

	"github.com/smarlowucf/cloud-metadata/go/internal/detect"
	"github.com/smarlowucf/cloud-metadata/go/internal/engine"
	"github.com/smarlowucf/cloud-metadata/go/internal/errs"
	"github.com/smarlowucf/cloud-metadata/go/internal/httpx"
	"github.com/smarlowucf/cloud-metadata/go/internal/pycompat"
	"github.com/smarlowucf/cloud-metadata/go/internal/spec"
)

// Prog is the name that messages start with.
const Prog = "cloud-metadata"

// Exit codes.
const (
	ExitOK       = 0
	ExitError    = 1
	ExitProvider = 2
	ExitKey      = 3
	ExitIMDS     = 4
	// ExitUsage is what argparse uses for bad usage.
	ExitUsage = 2
)

var httpxDefaultTimeout = httpx.DefaultTimeout

// App is the command line tool with everything it depends on, so that tests
// can replace the network and the environment.
type App struct {
	Registry *spec.Registry
	Client   *httpx.Client
	Stdout   io.Writer
	Stderr   io.Writer
	// Getenv looks up an environment variable. It defaults to os.LookupEnv.
	Getenv func(string) (string, bool)
}

// ExitCode maps an error to the process exit code.
func ExitCode(err error) int {
	switch errs.KindOf(err) {
	case errs.ProviderNotDetected, errs.Usage:
		return ExitProvider
	case errs.KeyNotAvailable:
		return ExitKey
	case errs.MetadataUnavailable:
		return ExitIMDS
	}
	return ExitError
}

// Run runs the command line tool with the arguments after the program name and
// returns the exit code.
func (a *App) Run(args []string) int {
	p, usage := parse(args)
	if usage != nil {
		if usage.output != "" {
			fmt.Fprint(a.Stdout, usage.output)
			return ExitOK
		}
		fmt.Fprintf(a.Stderr, "%s\n%s: error: %s\n", usage.usage, usage.prog, usage.message)
		return ExitUsage
	}
	if err := a.run(p); err != nil {
		fmt.Fprintf(a.Stderr, "%s: error: %s\n", Prog, err)
		return ExitCode(err)
	}
	return ExitOK
}

type session struct {
	app      *App
	engine   *engine.Engine
	detector *detect.Detector
	timeout  time.Duration
}

func (a *App) run(p *parsed) error {
	log := engine.NewLogger(a.Stderr)
	eng := engine.New(a.Client, log)
	eng.APIVersion = p.apiVersion
	s := &session{
		app:    a,
		engine: eng,
		detector: &detect.Detector{
			Engine: eng, Registry: a.Registry, Log: log, Getenv: a.Getenv,
		},
		timeout: p.timeout,
	}
	switch p.command.name {
	case "provider":
		return s.provider()
	case "keys":
		return s.keys(p)
	case "get":
		return s.get(p)
	case "query":
		return s.query(p)
	case "identity":
		return s.identity(p)
	case "fetch":
		return s.fetch(p)
	case "versions":
		return s.versions(p)
	default:
		return s.raw(p)
	}
}

func (s *session) println(text string) { fmt.Fprintln(s.app.Stdout, text) }

// spec returns the named provider, or the detected one if there is no name.
func (s *session) spec(provider *string) (*spec.Spec, error) {
	if provider == nil {
		name, err := s.detector.Detect(s.timeout)
		if err != nil {
			return nil, err
		}
		return s.app.Registry.Get(name)
	}
	return s.app.Registry.Get(*provider)
}

func (s *session) provider() error {
	name, err := s.detector.Detect(s.timeout)
	if err != nil {
		return err
	}
	s.println(name)
	return nil
}

func (s *session) keys(p *parsed) error {
	provider, err := s.spec(p.provider)
	if err != nil {
		return err
	}
	return s.printList(provider.KeyNames(), p.format, "key")
}

// printList prints a list of values. Text is one per line, and nothing if the
// list is empty.
func (s *session) printList(values []string, format, name string) error {
	if format == "text" {
		for _, value := range values {
			s.println(value)
		}
		return nil
	}
	text, err := renderList(values, format, name)
	if err != nil {
		return err
	}
	s.println(text)
	return nil
}

func (s *session) printPair(name, value, format string) error {
	text, err := render([]pair{{name, value}}, format)
	if err != nil {
		return err
	}
	s.println(text)
	return nil
}

func (s *session) versions(p *parsed) error {
	provider, err := s.spec(p.provider)
	if err != nil {
		return err
	}
	versions, err := s.engine.APIVersions(provider, s.timeout)
	if err != nil {
		return err
	}
	return s.printList(versions, p.format, "version")
}

func (s *session) get(p *parsed) error {
	provider, err := s.spec(p.provider)
	if err != nil {
		return err
	}
	value, err := s.engine.Resolve(provider, p.positional, s.timeout)
	if err != nil {
		return err
	}
	return s.printPair(p.positional, value, p.format)
}

func (s *session) query(p *parsed) error {
	provider, err := s.spec(p.provider)
	if err != nil {
		return err
	}
	result, err := s.engine.Evaluate(provider, &p.positional, p.document, s.timeout)
	if err != nil {
		return err
	}
	if text, ok := result.String(); ok && p.format == "text" {
		s.println(text)
		return nil
	}
	text, err := result.JSON(true)
	if err != nil {
		return err
	}
	s.println(text)
	return nil
}

func (s *session) fetch(p *parsed) error {
	provider, err := s.spec(p.provider)
	if err != nil {
		return err
	}
	body, err := s.engine.Fetch(provider, p.positional, s.timeout)
	if err != nil {
		return err
	}
	return s.printPair("value", body, p.format)
}

func (s *session) identity(p *parsed) error {
	params := make([]engine.Param, 0, len(p.params))
	seen := map[string]bool{}
	for _, given := range p.params {
		if seen[given.name] {
			return errs.New(errs.Usage, "parameter %s was given more than once", pycompat.Repr(given.name))
		}
		seen[given.name] = true
		params = append(params, engine.Param{Name: given.name, Value: given.value})
	}
	provider, err := s.spec(p.provider)
	if err != nil {
		return err
	}
	token, err := s.engine.FetchIdentity(provider, p.positional, params, s.timeout)
	if err != nil {
		return err
	}
	return s.printPair(p.positional, token, p.format)
}

func (s *session) raw(p *parsed) error {
	provider, err := s.spec(p.provider)
	if err != nil {
		return err
	}
	value, err := s.engine.Raw(provider, p.document, s.timeout)
	if err != nil {
		return err
	}
	if text, ok := value.(string); ok && p.format == "text" {
		s.println(text)
		return nil
	}
	text, err := pycompat.Encode(value, true)
	if err != nil {
		return err
	}
	s.println(text)
	return nil
}

// Main is the entry point: it runs the tool with the process's arguments and
// streams, and returns the exit code.
func Main(args []string) int {
	registry, err := spec.Builtins()
	if err != nil {
		fmt.Fprintf(os.Stderr, "%s: error: the built-in providers are broken: %v\n", Prog, err)
		return ExitError
	}
	app := &App{Registry: registry, Client: httpx.New(), Stdout: os.Stdout, Stderr: os.Stderr}
	return app.Run(args)
}
