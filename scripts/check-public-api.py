#!/usr/bin/env python3
"""Check the pinned Blood toolchain's two public API inventories."""
import argparse
import difflib
import json
import pathlib
import subprocess
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
BASELINE = ROOT / "docs/API_SIGNATURES.txt"
PACKAGES = ("blood_ratelimit", "blood_ratelimit_http")


def command(args, *, clean_stderr=False):
    proc = subprocess.run(args, cwd=ROOT, text=True, encoding="utf-8", capture_output=True)
    if proc.stderr:
        print(proc.stderr, file=sys.stderr, end="")
    if proc.returncode or (clean_stderr and proc.stderr.strip()):
        raise RuntimeError(f"{' '.join(args)} failed or emitted signature diagnostics")
    return proc.stdout


def source_index():
    # The official generator's canned header describes Blood's own std/pkg
    # tree. Keep only its emitted package markers and opaque signature lines.
    # This is not a parser for Blood source declarations.
    output = command(["blood-dev", "gen-std-sig", "--root", str(ROOT), "pkg"], clean_stderr=True)
    groups = {}
    owner = None
    for line in output.splitlines():
        if line.startswith("# package "):
            owner = line.removeprefix("# package ")
            if owner not in PACKAGES:
                raise RuntimeError(f"Unexpected public package in official index: {owner}")
            groups.setdefault(owner, [])
        elif line == "# package":
            raise RuntimeError("Public signature outside a named package")
        elif line and not line.startswith("#"):
            if owner is None:
                raise RuntimeError("Public signature outside a package marker")
            groups[owner].append(line)
    if set(groups) != set(PACKAGES) or not all(groups.values()):
        raise RuntimeError("Missing public definitions for one or both packages")
    lines = []
    for owner in sorted(groups):
        lines.append(f"# package {owner}")
        lines.extend(sorted(groups[owner]))
    return lines, sum(map(len, groups.values()))


def compiler_index():
    # Compiler-mediated public query includes derived Eq/Show impls; ignore
    # implementation-dependent source locations, call counts and complexity.
    output = command(["blood", "map", "--sig", "--json", "--frozen", "--limit", "1024",
                      "--in", "pkg/limiter", "--in", "pkg/http_adapter"])
    data = json.loads(output)
    if data.get("skipped") != 0 or not data.get("sigs"):
        raise RuntimeError("Compiler signature query incomplete or empty")
    lines = []
    for item in data["sigs"]:
        sig = item["sig"]
        if (item["visibility"] != "pub" or
                not item["file"].startswith(("pkg/limiter/", "pkg/http_adapter/")) or
                not isinstance(sig, str) or not sig or "\n" in sig):
            raise RuntimeError("Unexpected compiler public signature entry")
        lines.append(sig)
    return sorted(lines)


def snapshot():
    blood_version = command(["blood", "--version"]).strip()
    dev_version = command(["blood-dev", "--version"]).strip()
    if not blood_version.startswith("blood 0.0.30 (") or dev_version != "blood-dev 0.4.0":
        raise RuntimeError("Use the pinned Blood 0.0.30 archive (bundled blood-dev 0.4.0)")
    source, count = source_index()
    compiler = compiler_index()
    text = "\n".join([
        "# Public API freeze: Blood 0.0.30 and bundled blood-dev 0.4.0",
        "# Intentionally regenerate with: python3 scripts/check-public-api.py --write",
        "# Official public-definition index (fields, cases and signatures)",
        *source,
        "# Compiler-visible public signatures and trait implementations",
        *compiler,
        "",
    ])
    return text, count, len(compiler)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--write", action="store_true", help="intentionally replace the reviewed baseline")
    args = parser.parse_args()
    current, source_count, compiler_count = snapshot()
    if args.write:
        BASELINE.write_text(current, encoding="utf-8")
        print(f"Updated {BASELINE.relative_to(ROOT)}; review the API diff before committing")
    else:
        expected = BASELINE.read_text(encoding="utf-8")
        if expected != current:
            print("Public API changed; do not refresh the freeze without reviewing compatibility", file=sys.stderr)
            sys.stderr.writelines(difflib.unified_diff(
                expected.splitlines(keepends=True), current.splitlines(keepends=True),
                fromfile="reviewed API", tofile="current API",
            ))
            return 1
    print(f"Public API inventory: {source_count} source definitions, {compiler_count} compiler signatures")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except (OSError, RuntimeError, KeyError, TypeError, ValueError) as error:
        print(f"Public API gate failed: {error}", file=sys.stderr)
        sys.exit(1)
