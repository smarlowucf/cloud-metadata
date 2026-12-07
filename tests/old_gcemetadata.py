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

"""Run the unmodified old gcemetadata tool against the fake GCE server.

The old checkout is found through ``GCEMETADATA_OLD`` or, if that is not set,
as ``../gcemetadata`` next to this repository. Without it the tests that need
it are skipped. The old tool probes real sockets, so the runner replaces its
connectivity check and its ``urlopen``.
"""

import json
import os
import subprocess
import sys
from pathlib import Path

OLD = Path(
    os.environ.get(
        "GCEMETADATA_OLD", Path(__file__).parent.parent.parent / "gcemetadata"
    )
)
TESTS = Path(__file__).parent

RUNNER = """
import json, runpy, sys
sys.path.insert(0, sys.argv[1])
sys.path.insert(1, sys.argv[2])
import gce_fake
import gcemetadata.gcemetadata as old
spec = json.loads(sys.argv[3])
fake = gce_fake.FakeGce(spec["tree"], spec["versions"], down=spec["down"])
def connect(self, port):
    self.server = "metadata.google.internal"
    return not fake.down
old.GCEMetadata._test_connectivity = connect
old.urllib.request.urlopen = fake
script = sys.argv[5]
sys.argv = ["gcemetadata", *json.loads(sys.argv[4])]
runpy.run_path(script, run_name="__main__")
"""


def available():
    """Return True if the old tool can be run."""
    return (OLD / "gcemetadata").is_file() and (OLD / "lib" / "gcemetadata").is_dir()


def run_old(argv, fake, *, cwd=None):
    """Run the old tool and return ``(stdout, stderr, exit status)``."""
    spec = {"tree": fake.tree, "versions": fake.versions, "down": fake.down}
    result = subprocess.run(  # noqa: S603
        [
            sys.executable,
            "-c",
            RUNNER,
            str(OLD / "lib"),
            str(TESTS),
            json.dumps(spec),
            json.dumps(list(argv)),
            str(OLD / "gcemetadata"),
        ],
        capture_output=True,
        text=True,
        check=False,
        cwd=cwd,
        timeout=60,
    )
    return result.stdout, result.stderr, result.returncode
