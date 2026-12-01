#!/bin/sh
# Copy the canonical provider tables from the Python package into the Go tree,
# where go:embed can reach them. The spec package tests fail if the copy is
# out of date.
set -eu

root=$(cd "$(dirname "$0")/../.." && pwd)
src="$root/src/cloud_metadata/providers/data"
dst="$root/go/internal/spec/data"

mkdir -p "$dst"
rm -f "$dst"/*.json
cp "$src"/*.json "$dst"/
