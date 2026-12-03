.PHONY: lint fmt typecheck test build check
.PHONY: go-fmt go-vet go-test go-race go-vuln go-build go-check
.PHONY: image rpm-sources check-all

lint:
	poetry run ruff check
	poetry run ruff format --check

fmt:
	poetry run ruff check --fix
	poetry run ruff format

typecheck:
	poetry run mypy src

test:
	poetry run pytest --cov --cov-report=term-missing

build:
	poetry build

check: lint typecheck test build

# The Go port in go/. These need a Go toolchain; go-race also needs gcc and the
# race runtime (the go1.27-race package on openSUSE).
GO ?= go
export GOTOOLCHAIN ?= local

go-fmt:
	@test -z "$$(cd go && gofmt -l .)" || { echo "gofmt needs to run on:"; (cd go && gofmt -l .); exit 1; }

go-vet:
	cd go && $(GO) vet ./...

# The tests include the checks that the embedded provider data and the test
# corpora match the Python package.
go-test:
	cd go && $(GO) test -count=1 ./...

go-race:
	cd go && $(GO) test -race -count=1 ./...

go-vuln:
	cd go && govulncheck ./...

# The Go binary reports the version of the Python package, which
# bump-my-version keeps up to date.
VERSION ?= $(shell sed -n 's/^__version__ = "\(.*\)"$$/\1/p' src/cloud_metadata/__init__.py)
GO_VERSION_FLAG = -X github.com/smarlowucf/cloud-metadata/go/internal/cli.Version=$(VERSION)

# A static binary, like the one in the container image.
go-build:
	cd go && CGO_ENABLED=0 $(GO) build -trimpath -buildvcs=false -ldflags "-s -w $(GO_VERSION_FLAG)" -o ../dist/cloud-metadata ./cmd/cloud-metadata

go-check: go-fmt go-vet go-test

check-all: check go-check

# Needs podman or docker. IMAGE_TOOL picks one.
IMAGE_TOOL ?= $(shell command -v podman || command -v docker)

image:
	@test -n "$(IMAGE_TOOL)" || { echo "image needs podman or docker" >&2; exit 1; }
	$(IMAGE_TOOL) build --build-arg VERSION=$(VERSION) -t cloud-metadata -f go/Containerfile go

rpm-sources:
	go/scripts/make-rpm-sources.sh dist
