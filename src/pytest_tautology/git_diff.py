"""Worktree-safe git diff and hunk line-range resolution."""

from __future__ import annotations

import re
import shutil
import subprocess
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

_HUNK_HEADER_RE = re.compile(r"^@@ -\d+(?:,(\d+))? \+(\d+)(?:,(\d+))? @@")


class GitDiffError(RuntimeError):
    """Raised when git diff scope cannot be resolved."""


@dataclass(frozen=True, slots=True)
class GitDiffScope:
    """Resolved repository/worktree root and changed file line filters."""

    repo_root: Path
    changed_files: dict[Path, set[int] | None]


def _unescape_git_path(raw: str) -> str:
    """Strip surrounding quotes and basic C-style escapes from a git diff path."""
    if len(raw) >= 2 and raw[0] == '"' and raw[-1] == '"':
        inner = raw[1:-1]
        return inner.replace(r"\\", "\\").replace(r"\"", '"').replace(r"\t", "\t")
    return raw


def parse_unified_diff_lines(diff_text: str) -> dict[str, set[int]]:
    """Parse unified diff output (`-U0`) into `{relative_path: modified_line_numbers}`."""
    changed: dict[str, set[int]] = {}
    current_file: str | None = None
    in_header = True
    remaining_old = 0
    remaining_new = 0

    for line in diff_text.splitlines():
        if line.startswith("diff --git "):
            current_file = None
            in_header = True
            remaining_old = 0
            remaining_new = 0
            continue

        if remaining_old > 0 or remaining_new > 0:
            if line.startswith("+"):
                remaining_new = max(0, remaining_new - 1)
                continue
            if line.startswith("-"):
                remaining_old = max(0, remaining_old - 1)
                continue
            if line.startswith(" "):
                remaining_old = max(0, remaining_old - 1)
                remaining_new = max(0, remaining_new - 1)
                continue
            if line.startswith("\\"):
                continue
            remaining_old = 0
            remaining_new = 0

        if line.startswith("--- "):
            in_header = True
            continue

        if in_header and line.startswith("+++ "):
            in_header = False
            raw_path = line[4:].split("\t", 1)[0].strip()
            if raw_path == "/dev/null":
                current_file = None
                continue
            unquoted = _unescape_git_path(raw_path)
            rel_path = unquoted[2:] if unquoted.startswith("b/") else unquoted
            current_file = rel_path
            changed.setdefault(current_file, set())
            continue

        if current_file is None:
            continue

        match = _HUNK_HEADER_RE.match(line)
        if match is not None:
            in_header = False
            old_count_str = match.group(1)
            new_start = int(match.group(2))
            new_count_str = match.group(3)
            remaining_old = 1 if old_count_str is None else int(old_count_str)
            remaining_new = 1 if new_count_str is None else int(new_count_str)
            if remaining_new > 0:
                changed[current_file].update(range(new_start, new_start + remaining_new))

    return changed


def _run_git(
    git_bin: str,
    args: Sequence[str],
    cwd: Path,
) -> subprocess.CompletedProcess[str]:
    """Execute git with an explicit argv list and no shell interpolation."""
    return subprocess.run(  # noqa: S603
        [git_bin, *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        check=False,
    )


def _ref_exists(git_bin: str, repo_root: Path, ref: str) -> bool:
    """Return True if `ref` resolves to a valid commit in `repo_root`."""
    if not ref or ref.startswith("-"):
        return False
    proc = _run_git(git_bin, ["rev-parse", "--verify", "--quiet", f"{ref}^{{commit}}"], repo_root)
    return proc.returncode == 0


def _resolve_diff_base(git_bin: str, repo_root: Path, base: str) -> str | None:
    """Resolve the merge-base commit for `base`, falling back cleanly to `HEAD`."""
    has_head = _ref_exists(git_bin, repo_root, "HEAD")

    if _ref_exists(git_bin, repo_root, base):
        if has_head:
            mb = _run_git(git_bin, ["merge-base", base, "HEAD"], repo_root)
            if mb.returncode == 0 and mb.stdout.strip():
                return mb.stdout.strip()
        return base

    if has_head:
        return "HEAD"

    return None


def _merge_diff_output(
    changed_files: dict[Path, set[int] | None],
    repo_root: Path,
    diff_text: str,
) -> None:
    """Parse unified diff text and merge normalized paths and line numbers into `changed_files`."""
    for rel_path, lines in parse_unified_diff_lines(diff_text).items():
        if not lines:
            continue
        abs_path = (repo_root / rel_path).resolve()
        if not abs_path.is_file():
            continue
        if abs_path in changed_files:
            existing = changed_files[abs_path]
            if existing is not None:
                existing.update(lines)
        else:
            changed_files[abs_path] = set(lines)


def resolve_git_diff(cwd: Path, base: str = "origin/main") -> GitDiffScope:
    """Resolve modified line numbers and untracked files relative to `base` (worktree-safe)."""
    if not base.strip() or base.strip().startswith("-"):
        raise GitDiffError(
            f"Invalid git base ref {base!r}: ref must be non-empty and must not start with '-'"
        )

    git_bin = shutil.which("git")
    if git_bin is None:
        raise GitDiffError("git executable not found on PATH")

    work_dir = cwd.parent if cwd.is_file() else cwd
    if not work_dir.exists():
        raise GitDiffError(f"Working directory does not exist: {cwd}")

    top_proc = _run_git(git_bin, ["rev-parse", "--show-toplevel"], work_dir)
    if top_proc.returncode != 0 or not top_proc.stdout.strip():
        detail = top_proc.stderr.strip() or "not a git repository"
        raise GitDiffError(f"Failed to resolve git repository root from {cwd}: {detail}")

    repo_root = Path(top_proc.stdout.strip()).resolve()
    changed_files: dict[Path, set[int] | None] = {}

    diff_base = _resolve_diff_base(git_bin, repo_root, base)
    common_diff_args = [
        "-c",
        "core.quotepath=false",
        "-c",
        "diff.mnemonicPrefix=false",
        "-c",
        "diff.noprefix=false",
        "diff",
        "-U0",
        "--no-color",
        "--no-ext-diff",
        "--src-prefix=a/",
        "--dst-prefix=b/",
    ]

    if diff_base is not None:
        diff_proc = _run_git(git_bin, [*common_diff_args, diff_base, "--"], repo_root)
        if diff_proc.returncode != 0:
            raise GitDiffError(f"git diff failed: {diff_proc.stderr.strip()}")
        _merge_diff_output(changed_files, repo_root, diff_proc.stdout)
    else:
        for extra in (["--cached", "--"], ["--"]):
            diff_proc = _run_git(git_bin, [*common_diff_args, *extra], repo_root)
            if diff_proc.returncode != 0:
                raise GitDiffError(f"git diff failed: {diff_proc.stderr.strip()}")
            _merge_diff_output(changed_files, repo_root, diff_proc.stdout)

    untracked_proc = _run_git(
        git_bin,
        ["ls-files", "--others", "--exclude-standard", "-z"],
        repo_root,
    )
    if untracked_proc.returncode != 0:
        raise GitDiffError(f"git ls-files failed: {untracked_proc.stderr.strip()}")

    for rel_str in untracked_proc.stdout.split("\0"):
        if not rel_str:
            continue
        abs_path = (repo_root / rel_str).resolve()
        if abs_path.is_file():
            changed_files[abs_path] = None

    return GitDiffScope(repo_root=repo_root, changed_files=changed_files)


__all__ = [
    "GitDiffError",
    "GitDiffScope",
    "parse_unified_diff_lines",
    "resolve_git_diff",
]
