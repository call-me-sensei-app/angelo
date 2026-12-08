# SPDX-FileCopyrightText: 2026 Hyperbond Studio Pte. Ltd.
# SPDX-License-Identifier: GPL-2.0-or-later
"""Print the full host gate as sorted JSON rows and hash the rows with their LF terminators."""

import hashlib
import json
from time import perf_counter

from run_address_identity_gate import gate_findings


def main():
    start = perf_counter()
    findings = gate_findings()
    elapsed = perf_counter() - start
    digest = hashlib.sha256()
    for finding in findings:
        site = finding.site
        row = json.dumps(((site.file, site.line, site.column, site.occurrence), finding.kind, finding.detail),
                         ensure_ascii=True, separators=(",", ":"))
        print(row)
        digest.update(row.encode("utf-8") + b"\n")
    print(f"sha256 {digest.hexdigest()}")
    print(f"seconds {elapsed:.3f} findings {len(findings)}")


if __name__ == "__main__":
    main()
