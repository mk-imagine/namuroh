"""CI's git checks (#15, #16), on throwaway repositories."""

import os
import subprocess
from pathlib import Path

import pytest

import check_changes

ENV = {"GIT_AUTHOR_NAME": "test", "GIT_AUTHOR_EMAIL": "test@example.invalid",
       "GIT_COMMITTER_NAME": "test", "GIT_COMMITTER_EMAIL": "test@example.invalid"}


def git(repo: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(repo), *args], check=True, capture_output=True, text=True,
                          env={**os.environ, **ENV}).stdout


def commit(repo: Path, files: dict[str, str | None], message: str) -> None:
    for rel, text in files.items():
        p = repo / rel
        if text is None:
            git(repo, "rm", "-q", rel)
            continue
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
        git(repo, "add", rel)
    git(repo, "commit", "-q", "-m", message)


@pytest.fixture
def repo(tmp_path, monkeypatch):
    git(tmp_path, "init", "-q", "-b", "main")
    commit(tmp_path, {
        "migrations/svc_a/001_first.sql": "create table a1 (x number)",
        "migrations/svc_a/002_second.sql": "create table a2 (x number)",
        "migrations/_admin/001_users.sql": "create user svc_a identified by \"{{SVC_A_PASSWORD}}\"",
    }, "main")
    git(tmp_path, "switch", "-q", "-c", "branch")
    monkeypatch.chdir(tmp_path)
    return tmp_path


def run(base="main"):
    return check_changes.check(base, "migrations")


def test_a_new_file_after_the_newest_passes(repo):
    commit(repo, {"migrations/svc_a/003_third.sql": "create table a3 (x number)",
                  "migrations/svc_b/001_new_schema.sql": "create table b1 (x number)"}, "add")
    assert run() == []


def test_editing_a_file_on_main_fails(repo):  # 16
    commit(repo, {"migrations/svc_a/001_first.sql": "create table a1 (x number, y number)"}, "edit")
    assert run() == ["svc_a/001_first.sql: this branch edits a migration already on main; add a new file instead"]


def test_deleting_or_renaming_a_file_on_main_fails(repo):  # 16
    git(repo, "mv", "migrations/svc_a/002_second.sql", "migrations/svc_a/003_second.sql")
    git(repo, "commit", "-q", "-m", "rename")
    found = run()
    assert any("002_second.sql: this branch deletes or renames" in p for p in found)
    assert len(found) == 1  # the new name sorts after main's newest, so only the deletion fails


def test_a_new_file_must_sort_after_main_even_when_main_moved_on(repo):  # 15
    commit(repo, {"migrations/svc_a/003_mine.sql": "create table m (x number)"}, "branch adds 003")
    git(repo, "switch", "-q", "main")
    commit(repo, {"migrations/svc_a/003_theirs.sql": "create table t (x number)"}, "main adds 003")
    git(repo, "switch", "-q", "branch")
    assert run() == ["svc_a/003_mine.sql: must sort after 003_theirs.sql, the newest in its folder on main;"
                     " renumber it after rebasing"]


def test_the_static_rules_run_on_the_branch(repo):
    commit(repo, {"migrations/svc_a/3_bad.sql": "create table b (x number)"}, "bad name")
    assert any("3_bad.sql" in p for p in run())


def test_other_files_are_ignored(repo):
    commit(repo, {"migrations/README.md": "edited", "migrations/svc_a/README.md": "notes"}, "docs")
    assert run() == []
