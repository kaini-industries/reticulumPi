#!/usr/bin/env python3
"""Validate documentation links, the generated code reference, and CLI help snapshots."""

from __future__ import annotations

import argparse
import difflib
import os
import re
import subprocess
import sys
from pathlib import Path
from urllib.parse import unquote, urlsplit

try:
    from tools.generate_docs_reference import REFERENCE_PATH, reference_diff, write_reference
except ModuleNotFoundError:  # Direct ``python tools/check_docs.py`` execution.
    from generate_docs_reference import REFERENCE_PATH, reference_diff, write_reference


ROOT = Path(__file__).resolve().parents[1]
ROOT_DOCUMENTS = (
    Path("AUDIT-2026-05-06.md"),
    Path("CHANGELOG.md"),
    Path("CLAUDE.md"),
    Path("CONTRIBUTING.md"),
    Path("README.md"),
    Path("SECURITY.md"),
)
SNAPSHOT_COMMANDS = {
    Path("docs/cli-help/reticulumpi.txt"): ("reticulumpi.cli", "--help"),
    Path("docs/cli-help/reticulumpi-admin.txt"): (
        "reticulumpi.admin_cli",
        "--help",
    ),
}
MARKDOWN_LINK = re.compile(r"!?\[[^]]*\]\(([^)]+)\)")


def _relative(path: Path) -> Path:
    return path.resolve().relative_to(ROOT)


def _display(path: Path) -> Path:
    resolved = path.resolve()
    return _relative(resolved) if resolved.is_relative_to(ROOT) else resolved


def markdown_files() -> tuple[Path, ...]:
    """Return every repository Markdown document in deterministic order."""

    files = [*(ROOT / path for path in ROOT_DOCUMENTS), *(ROOT / "docs").rglob("*.md")]
    return tuple(sorted(path.resolve() for path in files if path.is_file()))


def _link_target(raw: str) -> str:
    value = raw.strip()
    if value.startswith("<") and ">" in value:
        return value[1 : value.index(">")]
    return value.split(maxsplit=1)[0]


def check_local_links(files: tuple[Path, ...] | list[Path]) -> list[str]:
    """Return diagnostics for missing local inline Markdown links and images."""

    errors: list[str] = []
    for document in sorted(Path(path).resolve() for path in files):
        text = document.read_text(encoding="utf-8")
        for match in MARKDOWN_LINK.finditer(text):
            raw_target = _link_target(match.group(1))
            parsed = urlsplit(raw_target)
            if parsed.scheme or parsed.netloc or not parsed.path:
                continue
            decoded = unquote(parsed.path)
            target = (
                ROOT / decoded.lstrip("/") if decoded.startswith("/") else document.parent / decoded
            )
            if not target.resolve().exists():
                line = text.count("\n", 0, match.start()) + 1
                errors.append(
                    f"{_display(document)}:{line}: missing local link target: {raw_target}"
                )
    return errors


def _capture_help(module: str, *arguments: str) -> str:
    environment = dict(os.environ)
    python_path = str(ROOT / "src")
    if environment.get("PYTHONPATH"):
        python_path += os.pathsep + environment["PYTHONPATH"]
    environment.update(
        {
            "COLUMNS": "80",
            "LANG": "C",
            "LC_ALL": "C",
            "PYTHONHASHSEED": "0",
            "PYTHONPATH": python_path,
            "PYTHONUTF8": "1",
            "TERM": "dumb",
        }
    )
    result = subprocess.run(
        [sys.executable, "-m", module, *arguments],
        cwd=ROOT,
        env=environment,
        check=False,
        capture_output=True,
        text=True,
        encoding="utf-8",
    )
    if result.returncode != 0:
        detail = result.stderr.strip() or f"exit status {result.returncode}"
        raise RuntimeError(f"{module} help failed: {detail}")
    if result.stderr.strip():
        raise RuntimeError(f"{module} help wrote to stderr: {result.stderr.strip()}")
    normalized = "\n".join(line.rstrip() for line in result.stdout.splitlines())
    return normalized.rstrip() + "\n"


def check_help_snapshots(*, refresh: bool = False) -> list[str]:
    """Compare deterministic CLI help with committed snapshots, or refresh them."""

    errors: list[str] = []
    for relative, command in sorted(SNAPSHOT_COMMANDS.items()):
        snapshot = ROOT / relative
        try:
            actual = _capture_help(*command)
        except RuntimeError as exc:
            errors.append(str(exc))
            continue
        if refresh:
            snapshot.parent.mkdir(parents=True, exist_ok=True)
            snapshot.write_text(actual, encoding="utf-8")
            continue
        if not snapshot.is_file():
            errors.append(
                f"{relative}: help snapshot is missing; run "
                "`python tools/check_docs.py --refresh-help`"
            )
            continue
        expected = snapshot.read_text(encoding="utf-8")
        if expected != actual:
            diff = "".join(
                difflib.unified_diff(
                    expected.splitlines(keepends=True),
                    actual.splitlines(keepends=True),
                    fromfile=str(relative),
                    tofile=f"current {command[0]} --help",
                )
            )
            errors.append(
                f"{relative}: CLI help changed; review it and refresh intentionally:\n{diff}"
            )
    return errors


def check_generated_reference(*, refresh: bool = False) -> list[str]:
    """Compare generated route/default/plugin/event docs with current code."""

    if refresh:
        write_reference()
        return []
    difference = reference_diff()
    if difference is None:
        return []
    relative = REFERENCE_PATH.relative_to(ROOT)
    return [
        f"{relative}: generated code reference is stale; review source changes and run "
        f"`python tools/generate_docs_reference.py`:\n{difference}"
    ]


def run_checks(*, refresh_help: bool = False, refresh_generated: bool = False) -> list[str]:
    errors = check_generated_reference(refresh=refresh_generated)
    errors.extend(check_local_links(markdown_files()))
    errors.extend(check_help_snapshots(refresh=refresh_help))
    return errors


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--refresh-help",
        action="store_true",
        help="rewrite CLI help snapshots after reviewing an intentional CLI change",
    )
    parser.add_argument(
        "--refresh-generated",
        action="store_true",
        help="rewrite the source-derived route/default/plugin/event reference",
    )
    arguments = parser.parse_args(argv)
    errors = run_checks(
        refresh_help=arguments.refresh_help,
        refresh_generated=arguments.refresh_generated,
    )
    if errors:
        for error in errors:
            print(f"ERROR: {error}", file=sys.stderr)
        return 1
    action = "refreshed" if arguments.refresh_help or arguments.refresh_generated else "verified"
    print(f"Documentation links, generated references, and CLI help snapshots {action}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
