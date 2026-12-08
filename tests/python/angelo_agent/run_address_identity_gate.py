# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Release/CI gate for the whole add-on's address and session-number proofs."""

import suite_isolation  # noqa: F401  First: no real provider logins.

from contextlib import contextmanager
from importlib import import_module
from importlib.machinery import SourceFileLoader
from importlib.util import spec_from_file_location
from pathlib import Path
import sys


class ReaderLoader(SourceFileLoader):
    def __init__(self, name, path, source):
        super().__init__(name, str(path))
        self.source = source

    def get_code(self, fullname):
        return self.source_to_code(self.source, self.path)


class ReaderFinder:
    def __init__(self, snapshot):
        self.modules = {path.stem: (path, source) for path, source in snapshot.items()}

    def find_spec(self, fullname, _path=None, _target=None):
        if fullname in self.modules:
            path, source = self.modules[fullname]
            return spec_from_file_location(fullname, path, loader=ReaderLoader(fullname, path, source))
        return None


@contextmanager
def reader_sources(folder=Path(__file__).resolve().parent):
    """Load the gate's reader modules from captured source, including transitive imports."""
    snapshot = {path: path.read_bytes() for path in folder.glob("address_identity_*.py")}
    finder = ReaderFinder(snapshot)
    previous = {name: sys.modules.pop(name) for name in finder.modules if name in sys.modules}
    sys.meta_path.insert(0, finder)
    try:
        yield snapshot
    finally:
        sys.meta_path.remove(finder)
        for name in finder.modules:
            sys.modules.pop(name, None)
        sys.modules.update(previous)


def _findings(reading, snapshot):
    reading.READER_AT_IMPORT = reading.reader_hash(snapshot).digest()
    return reading.scan(reading.ADDON, reading.product_files(), cache=True,
                        lint_files=sorted(Path(__file__).parent.glob("*.py")))


def gate_findings():
    with reader_sources() as snapshot:
        return _findings(import_module("address_identity_reading"), snapshot)


def gate_problems(reading, audited, baseline, findings):
    """Proofs for the occurrences they claim; every other finding (a lint included) against the R12 baseline."""
    claimed = {proof.site for proof in audited.AUDITED}
    proven = [row for row in findings if row.kind not in reading.LINTS and row.site in claimed]
    problems = audited.check_proofs(proven, audited.AUDITED)
    problems.extend(baseline.check_baseline([row for row in findings if row not in proven]))
    return sorted(problems)


def main():
    with reader_sources() as snapshot:
        reading = import_module("address_identity_reading")
        audited = import_module("address_identity_audited")
        baseline = import_module("address_baseline_r12")
        findings = _findings(reading, snapshot)
        if "--emit-baseline" in sys.argv:
            claimed = {proof.site for proof in audited.AUDITED}
            print(baseline.emit([row for row in findings if row.kind in reading.LINTS or row.site not in claimed]))
            return 0
        problems = gate_problems(reading, audited, baseline, findings)
    if problems:
        print("\n".join(problems))
        return 1
    print(f"Address identity gate passed ({len(findings)} findings checked)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
