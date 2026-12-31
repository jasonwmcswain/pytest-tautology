"""Tests for worktree-safe git diff parsing and resolution."""

from __future__ import annotations

import subprocess
from pathlib import Path

import pytest

from pytest_tautology.config import TautologyConfig
from pytest_tautology.core.engine import TautologyEngine
from pytest_tautology.git_diff import (
    GitDiffError,
    GitDiffScope,
    parse_unified_diff_lines,
    resolve_git_diff,
)


def _git(cwd: Path, *args: str) -> str:
    proc = subprocess.run(
        ["git", *args],
        cwd=str(cwd),
        capture_output=True,
        text=True,
        check=True,
    )
    return proc.stdout.strip()


def _init_repo_with_worktree(tmp_path: Path) -> tuple[Path, Path]:
    """Create a real git repo on `main` and a linked worktree on `feat/test-branch`."""
    main_repo = tmp_path / "main-repo"
    main_repo.mkdir()
    _git(main_repo, "init", "-b", "main")
    _git(main_repo, "config", "user.name", "Test User")
    _git(main_repo, "config", "user.email", "test@example.com")

    tests_dir = main_repo / "tests"
    tests_dir.mkdir()
    (tests_dir / "test_committed.py").write_text(
        "def test_existing():\n    assert 1 + 1 == 2\n",
        encoding="utf-8",
    )
    (tests_dir / "test_staged.py").write_text(
        "def test_staged_base():\n    assert 2 + 2 == 4\n",
        encoding="utf-8",
    )
    (tests_dir / "test_unstaged.py").write_text(
        "def test_unstaged_base():\n    assert 3 + 3 == 6\n",
        encoding="utf-8",
    )
    _git(main_repo, "add", ".")
    _git(main_repo, "commit", "-m", "initial commit")

    worktree = tmp_path / "linked-worktree"
    _git(main_repo, "worktree", "add", "-b", "feat/test-branch", str(worktree))
    return main_repo, worktree


class TestParseUnifiedDiffLines:
    def test_added_modified_and_deleted_hunks(self) -> None:
        diff_text = (
            "diff --git a/tests/test_sample.py b/tests/test_sample.py\n"
            "index 1111111..2222222 100644\n"
            "--- a/tests/test_sample.py\n"
            "+++ b/tests/test_sample.py\n"
            "@@ -10,0 +11,3 @@ def test_added():\n"
            "+    x = 1\n"
            "+    y = 2\n"
            "+    assert x + y == 3\n"
            "@@ -5 +5 @@\n"
            "-    assert True\n"
            "+    assert 2 == 2\n"
            "diff --git a/tests/test_deleted_only.py b/tests/test_deleted_only.py\n"
            "index 3333333..4444444 100644\n"
            "--- a/tests/test_deleted_only.py\n"
            "+++ b/tests/test_deleted_only.py\n"
            "@@ -5,3 +4,0 @@\n"
            "-    old1\n"
            "-    old2\n"
            "-    old3\n"
            "diff --git a/tests/test_removed.py b/tests/test_removed.py\n"
            "deleted file mode 100644\n"
            "--- a/tests/test_removed.py\n"
            "+++ /dev/null\n"
            "@@ -1,2 +0,0 @@\n"
            "-def test_gone():\n"
            "-    assert True\n"
        )
        parsed = parse_unified_diff_lines(diff_text)

        assert parsed["tests/test_sample.py"] == {5, 11, 12, 13}
        assert parsed["tests/test_deleted_only.py"] == set()
        assert "tests/test_removed.py" not in parsed
        assert "/dev/null" not in parsed

    def test_added_lines_starting_with_plus_plus_not_misparsed_as_file_header(self) -> None:
        diff_text = (
            "diff --git a/tests/test_plus.py b/tests/test_plus.py\n"
            "index 1111111..2222222 100644\n"
            "--- a/tests/test_plus.py\n"
            "+++ b/tests/test_plus.py\n"
            "@@ -1,1 +1,3 @@\n"
            "--- old_divider\n"
            "+++ new_divider\n"
            "+x = 1\n"
            "+++ b/fake/injected.py\n"
            "@@ -10,0 +12,2 @@\n"
            "+    y = 2\n"
            "+    assert y == 2\n"
        )
        parsed = parse_unified_diff_lines(diff_text)

        assert parsed == {"tests/test_plus.py": {1, 2, 3, 12, 13}}


class TestResolveGitDiffWorktree:
    def test_worktree_committed_staged_unstaged_untracked_and_subdir(self, tmp_path: Path) -> None:
        _, worktree = _init_repo_with_worktree(tmp_path)

        # 1. Committed change on feature branch vs main (appends lines 3-5)
        committed_file = worktree / "tests" / "test_committed.py"
        committed_file.write_text(
            "def test_existing():\n"
            "    assert 1 + 1 == 2\n"
            "\n"
            "def test_added_in_branch():\n"
            "    assert True\n",
            encoding="utf-8",
        )
        _git(worktree, "add", "tests/test_committed.py")
        _git(worktree, "commit", "-m", "add test on feature branch")

        # 2. Staged edit inside linked worktree (modifies line 2)
        staged_file = worktree / "tests" / "test_staged.py"
        staged_file.write_text(
            "def test_staged_base():\n    assert True\n",
            encoding="utf-8",
        )
        _git(worktree, "add", "tests/test_staged.py")

        # 3. Unstaged edit inside linked worktree (appends lines 3-5)
        unstaged_file = worktree / "tests" / "test_unstaged.py"
        unstaged_file.write_text(
            "def test_unstaged_base():\n"
            "    assert 3 + 3 == 6\n"
            "\n"
            "def test_unstaged_new():\n"
            "    assert True\n",
            encoding="utf-8",
        )

        # 4. Untracked test file inside linked worktree
        untracked_file = worktree / "tests" / "test_untracked.py"
        untracked_file.write_text(
            "def test_brand_new():\n    assert True\n",
            encoding="utf-8",
        )

        # 5. Run from nested subdirectory inside the linked worktree
        subdir = worktree / "tests" / "nested"
        subdir.mkdir()

        scope = resolve_git_diff(subdir, base="main")

        assert isinstance(scope, GitDiffScope)
        assert scope.repo_root == worktree.resolve()
        assert scope.changed_files[committed_file.resolve()] == {3, 4, 5}
        assert scope.changed_files[staged_file.resolve()] == {2}
        assert scope.changed_files[unstaged_file.resolve()] == {3, 4, 5}
        assert scope.changed_files[untracked_file.resolve()] is None

        # Verify seamless integration with TautologyEngine line_filter
        engine = TautologyEngine(TautologyConfig(select=("TAU002",)))
        result = engine.audit_files(
            [committed_file, staged_file, unstaged_file, untracked_file],
            line_filter=scope.changed_files,
            root=scope.repo_root,
        )
        assert result.files_scanned == 4
        assert result.tests_scanned == 4
        assert sorted(f.test_name for f in result.findings) == [
            "test_added_in_branch",
            "test_brand_new",
            "test_staged_base",
            "test_unstaged_new",
        ]

    def test_missing_base_ref_falls_back_to_head(self, tmp_path: Path) -> None:
        _, worktree = _init_repo_with_worktree(tmp_path)

        unstaged_file = worktree / "tests" / "test_unstaged.py"
        unstaged_file.write_text(
            "def test_unstaged_base():\n    assert True\n",
            encoding="utf-8",
        )

        # `origin/main` does not exist in this local repo; should fall back cleanly to HEAD.
        scope = resolve_git_diff(worktree, base="origin/main")

        assert scope.repo_root == worktree.resolve()
        assert scope.changed_files[unstaged_file.resolve()] == {2}

    def test_outside_git_repo_raises_git_diff_error(self, tmp_path: Path) -> None:
        non_repo = tmp_path / "not-a-repo"
        non_repo.mkdir()

        with pytest.raises(GitDiffError):
            resolve_git_diff(non_repo, base="main")

    def test_quoted_paths_unborn_repo_and_error_conditions(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ) -> None:
        quoted_diff = (
            'diff --git "a/tests/with space.py" "b/tests/with space.py"\n'
            '--- "a/tests/with space.py"\n'
            '+++ "b/tests/with space.py"\n'
            "@@ -0,0 +1,2 @@\n"
            "+def test_spaced():\n"
            "+    assert True\n"
        )
        assert parse_unified_diff_lines(quoted_diff) == {"tests/with space.py": {1, 2}}

        # Unborn git repo (no commits yet): staged + untracked files still resolve cleanly.
        unborn = tmp_path / "unborn-repo"
        unborn.mkdir()
        _git(unborn, "init", "-b", "main")
        staged = unborn / "test_staged_only.py"
        staged.write_text("def test_s():\n    assert True\n", encoding="utf-8")
        _git(unborn, "add", "test_staged_only.py")
        untracked = unborn / "test_untracked_only.py"
        untracked.write_text("def test_u():\n    assert True\n", encoding="utf-8")

        scope = resolve_git_diff(staged, base="origin/main")
        assert scope.repo_root == unborn.resolve()
        assert scope.changed_files[staged.resolve()] == {1, 2}
        assert scope.changed_files[untracked.resolve()] is None

        # Non-existent cwd raises GitDiffError.
        with pytest.raises(GitDiffError):
            resolve_git_diff(tmp_path / "missing-dir", base="main")

        # Missing git binary raises GitDiffError.
        monkeypatch.setattr("pytest_tautology.git_diff.shutil.which", lambda _: None)
        with pytest.raises(GitDiffError):
            resolve_git_diff(unborn, base="main")

    def test_mnemonic_prefix_and_noprefix_gitconfig_handled(self, tmp_path: Path) -> None:
        main_repo, worktree = _init_repo_with_worktree(tmp_path)
        unstaged_file = worktree / "tests" / "test_unstaged.py"
        unstaged_file.write_text(
            "def test_unstaged_base():\n    assert True\n",
            encoding="utf-8",
        )

        # diff.mnemonicPrefix = true emits `+++ w/...` instead of `+++ b/...` unless overridden.
        _git(main_repo, "config", "diff.mnemonicPrefix", "true")
        scope_mnemonic = resolve_git_diff(worktree, base="main")
        assert scope_mnemonic.changed_files[unstaged_file.resolve()] == {2}

        # diff.noprefix = true omits prefixes completely unless overridden.
        _git(main_repo, "config", "diff.mnemonicPrefix", "false")
        _git(main_repo, "config", "diff.noprefix", "true")
        scope_noprefix = resolve_git_diff(worktree, base="main")
        assert scope_noprefix.changed_files[unstaged_file.resolve()] == {2}

    def test_non_utf8_diff_content_does_not_raise_unicode_decode_error(
        self, tmp_path: Path
    ) -> None:
        _, worktree = _init_repo_with_worktree(tmp_path)
        non_utf8_file = worktree / "tests" / "test_unstaged.py"
        non_utf8_file.write_bytes(b"# latin1: \xe9\xff\ndef test_unstaged_base():\n    assert 1\n")

        scope = resolve_git_diff(worktree, base="main")
        assert scope.changed_files[non_utf8_file.resolve()] == {1, 3}

    def test_rejects_option_like_or_empty_base_ref(self, tmp_path: Path) -> None:
        _, worktree = _init_repo_with_worktree(tmp_path)

        with pytest.raises(GitDiffError, match="Invalid git base ref"):
            resolve_git_diff(worktree, base="--output=/tmp/injected")
        with pytest.raises(GitDiffError, match="Invalid git base ref"):
            resolve_git_diff(worktree, base="-n")
        with pytest.raises(GitDiffError, match="Invalid git base ref"):
            resolve_git_diff(worktree, base="   ")

    def test_diff_separator_prevents_revision_filename_collision(self, tmp_path: Path) -> None:
        _, worktree = _init_repo_with_worktree(tmp_path)
        # Create a file named `HEAD` in repo root; without `--`, `git diff HEAD` fails as ambiguous.
        (worktree / "HEAD").write_text("not a git ref\n", encoding="utf-8")
        unstaged_file = worktree / "tests" / "test_unstaged.py"
        unstaged_file.write_text(
            "def test_unstaged_base():\n    assert True\n",
            encoding="utf-8",
        )

        # `origin/main` does not exist so `_resolve_diff_base` falls back literally to `"HEAD"`.
        scope = resolve_git_diff(worktree, base="origin/main")
        assert scope.changed_files[unstaged_file.resolve()] == {2}
