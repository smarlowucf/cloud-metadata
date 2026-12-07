# Copyright (c) 2026 SUSE LLC. All rights reserved.
#
# This file is part of cloud-metadata. cloud-metadata provides one command
# and one Python API that return the same standard instance metadata on every
# supported public cloud.
#
# This program is free software: you can redistribute it and/or modify
# it under the terms of the GNU General Public License as published by
# the Free Software Foundation, either version 3 of the License, or
# (at your option) any later version.
#
# This program is distributed in the hope that it will be useful,
# but WITHOUT ANY WARRANTY; without even the implied warranty of
# MERCHANTABILITY or FITNESS FOR A PARTICULAR PURPOSE.  See the
# GNU General Public License for more details.
#
# You should have received a copy of the GNU General Public License
# along with this program.  If not, see <http://www.gnu.org/licenses/>.

"""A fake GCE metadata server for the gcemetadata tests.

It serves a tree of leaf values, given as ``{"instance/name": "vm"}``. A
directory listing is made from the leaf paths: the entries come in the order
that they first occur, a directory has a trailing ``/``. The same object
replaces ``cloud_metadata._http._OPENER`` (``open``) and the ``urlopen`` of the
old gcemetadata library (``__call__``), so both tools read the same service.
"""

import io
import json
import urllib.error
from pathlib import Path
from urllib.parse import urlsplit

TREE_FILE = Path(__file__).parent / "fixtures" / "gcemetadata" / "tree.json"
ROOT = "/computeMetadata"


def load_tree():
    """Return the sanitized tree of a real instance, in its original order."""
    return json.loads(TREE_FILE.read_text(encoding="utf-8"))


class FakeResponse:
    """A response like the one that ``urlopen`` returns."""

    def __init__(self, body, status=200):
        self.status = status
        self._body = body

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


class FakeGce:
    """Serve a tree of leaves like the GCE metadata server."""

    def __init__(self, tree=None, versions=("v1",), *, down=False, overrides=None):
        # overrides maps a path below the version, such as "instance/disks", to
        # the body that is served for it, or to None for a 404.
        self.overrides = dict(overrides or {})
        self.tree = dict(load_tree() if tree is None else tree)
        self.versions = list(versions)
        self.down = down
        self.calls = []
        self.headers = []
        self.timeouts = []

    def listing(self, directory):
        """Return the entries of a directory, or None if there is none."""
        prefix = directory + "/" if directory else ""
        entries = []
        for path in self.tree:
            if not path.startswith(prefix):
                continue
            head, slash, _ = path[len(prefix) :].partition("/")
            entry = head + "/" if slash else head
            if entry not in entries:
                entries.append(entry)
        return "\n".join(entries) + "\n" if entries else None

    def answer(self, url):
        """Return the body for a URL, or None for a 404."""
        parts = urlsplit(url)
        path = parts.path.rstrip("/")
        if path == ROOT:
            if "" in self.overrides:
                return self.overrides[""]
            return "".join(f"{v}/\n" for v in self.versions)
        for version in self.versions:
            base = f"{ROOT}/{version}"
            if path == base or path.startswith(base + "/"):
                relative = path[len(base) :].strip("/")
                if relative in self.overrides:
                    return self.overrides[relative]
                if relative in self.tree:
                    return self.tree[relative].replace("{query}", parts.query)
                return self.listing(relative)
        return None

    def open(self, req, timeout=None):
        """Answer a request like ``urllib.request.OpenerDirector.open``."""
        self.calls.append(req.full_url)
        self.headers.append({k.lower(): v for k, v in req.header_items()})
        self.timeouts.append(timeout)
        if self.down:
            raise urllib.error.URLError("unreachable")
        body = self.answer(req.full_url)
        if body is None:
            raise urllib.error.HTTPError(
                req.full_url, 404, "Not Found", {}, io.BytesIO(b"")
            )
        return FakeResponse(body.encode())

    def __call__(self, req, timeout=None):
        """Answer a request like ``urllib.request.urlopen``."""
        return self.open(req, timeout)
