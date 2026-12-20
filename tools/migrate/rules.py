"""The migration rules that need no database (ADR 0003).

Shared by the runner (`migrate.py`) and CI's change check (`check_changes.py`).
Standard library only, so the change check runs without the runner's dependencies.
"""

from __future__ import annotations

import hashlib
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from pathlib import Path

ADMIN_FOLDER = "_admin"
FILE_NAME = re.compile(r"^(\d{3})_[a-z0-9_]+\.sql$")
SCHEMA_FOLDER = re.compile(r"^[a-z][a-z0-9_]{0,127}$")
PLACEHOLDER = re.compile(r"\{\{([A-Z][A-Z0-9_]*)\}\}")
SQLPLUS_SLASH = re.compile(r"^\s*/\s*$", re.MULTILINE)
ALLOWED_OTHER_FILES = {"README.md"}
# Oracle's limit on a password (CREATE USER; ORA-28218 past it).
PASSWORD_MAX_BYTES = 1024


class RuleError(Exception):
    """One or more broken rules; each message names its folder and file."""

    def __init__(self, problems: Sequence[str]):
        super().__init__("\n".join(problems))
        self.problems = list(problems)


@dataclass(frozen=True)
class Migration:
    folder: str
    name: str
    text: str  # as on disk, before placeholders are filled

    @property
    def path(self) -> str:
        return f"{self.folder}/{self.name}"

    @property
    def sha256(self) -> str:
        return sha256(self.text)


def sha256(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def with_secret_files(env: Mapping[str, str]) -> dict[str, str]:
    """The environment, with each secret given as a file read in (ADR 0013),
    and each password checked (#242).

    `ADMIN_PASSWORD_FILE` and `MIG_<NAME>_FILE` name files holding what
    `ADMIN_PASSWORD` and `MIG_<NAME>` would, which is how production hands
    secrets over. One trailing newline is dropped. Setting both, a file that
    can't be read, or an empty one is a RuleError. So is a `MIG_<NAME>_PASSWORD`,
    from a file or not, that a migration's text can't carry (`password_problem`),
    named by its variable and file, never its value. Every command reads the
    environment here first, so a password is refused before any SQL runs.
    """
    out = dict(env)
    source = {}  # how a problem names each password: its variable, and its file
    problems = []
    for key, path in env.items():
        name = key.removesuffix("_FILE")
        if name == key or not (name == "ADMIN_PASSWORD" or name.startswith("MIG_")):
            continue
        if name in env:
            problems.append(f"both {name} and {key} are set")
            continue
        try:
            text = Path(path).read_text(encoding="utf-8")
        except OSError as e:
            problems.append(f"{key}: {path}: {e.strerror}")
            continue
        text = text.removesuffix("\n").removesuffix("\r")
        if not text:
            problems.append(f"{key}: {path} is empty")
            continue
        out[name] = text
        del out[key]
        source[name] = f"{key}: {path}"
    for name, value in out.items():
        if name.startswith("MIG_") and name.endswith("_PASSWORD") and (problem := password_problem(value)):
            problems.append(f"{source.get(name, name)}: {problem}")
    if problems:
        raise RuleError(problems)
    return out


def password_problem(value: str) -> str | None:
    """Why a password can't go into a migration's text, or None (#242).

    Each `MIG_<NAME>_PASSWORD` fills a `{{<NAME>_PASSWORD}}` as it is: inside
    `identified by "…"`, which creates a database user, or, for the dump
    password, inside 019's `'…'`. So a password is printable ASCII but `"`
    and `'`, at most 1024 bytes:
    - `"` ends the quoted password, so `create user` fails, or reads the rest
      as more of the statement;
    - `'` ends 019's string; Autonomous Database refuses it in a password too;
    - a control character: Oracle's rules leave out the return character,
      python-oracledb refuses NUL, and a line break inside a secret file is
      a mistake, not part of a password;
    - outside ASCII: Oracle recommends ASCII alone, and an invisible character,
      such as a byte order mark, is easily missed;
    - past 1024 bytes, Oracle refuses it.
    The answer names what's wrong, never the value. ADMIN's password isn't
    checked: it only signs in, through the driver.
    """
    found = [f"a {q}" for q in ('"', "'") if q in value]
    if any(ord(c) < 0x20 or ord(c) == 0x7F for c in value):
        found.append("a control character, such as a line break")
    if any(ord(c) > 0x7F for c in value):
        found.append("a character outside ASCII")
    if (size := len(value.encode("utf-8"))) > PASSWORD_MAX_BYTES:
        found.append(f"{size} bytes, past Oracle's {PASSWORD_MAX_BYTES}")
    if not found:
        return None
    return (f"has {' and '.join(found)}; a password the migrations take is printable ASCII"
            f" but \" and ', at most {PASSWORD_MAX_BYTES} bytes (deploy/README.md)")


def owner_password_var(schema: str) -> str:
    """The environment variable holding a schema owner's password.

    The admin folder creates the owner with the same value, through the
    placeholder `{{<SCHEMA>_PASSWORD}}`, which reads `MIG_<SCHEMA>_PASSWORD`.
    """
    return f"MIG_{schema.upper()}_PASSWORD"


def check_folder_name(name: str) -> str | None:
    if name == ADMIN_FOLDER or SCHEMA_FOLDER.match(name):
        return None
    return f"{name}/: a schema folder's name is lowercase letters, digits and underscores, starting with a letter"


def check_file_name(folder: str, name: str) -> str | None:
    if FILE_NAME.match(name):
        return None
    return f"{folder}/{name}: a migration is named NNN_words.sql (three digits, lowercase words)"


def check_text(m: Migration) -> list[str]:
    """Static checks on one file's text."""
    problems = []
    code = [line for line in m.text.splitlines() if line.strip() and not line.strip().startswith("--")]
    if not code:
        problems.append(f"{m.path}: has no statement")
    if SQLPLUS_SLASH.search(m.text):
        problems.append(f"{m.path}: SQL*Plus's '/' line isn't accepted; Oracle refuses it (ADR 0003)")
    return problems


def load(root: Path) -> dict[str, list[Migration]]:
    """Read every folder under `root`, the admin folder first, each folder's files in order.

    Raises RuleError listing every problem found, so one run reports them all.
    """
    if not root.is_dir():
        raise RuleError([f"{root}: not a folder"])
    problems: list[str] = []
    folders: dict[str, list[Migration]] = {}
    for d in sorted(root.iterdir(), key=lambda p: (p.name != ADMIN_FOLDER, p.name)):
        if d.name.startswith(".") or not d.is_dir():
            continue
        if problem := check_folder_name(d.name):
            problems.append(problem)
            continue
        files: list[Migration] = []
        numbers: dict[str, str] = {}
        for f in sorted(d.iterdir()):
            if f.name.startswith(".") or f.name in ALLOWED_OTHER_FILES:
                continue
            if f.is_dir():
                problems.append(f"{d.name}/{f.name}/: a schema folder holds files only")
                continue
            if problem := check_file_name(d.name, f.name):
                problems.append(problem)
                continue
            number = FILE_NAME.match(f.name).group(1)
            if number in numbers:
                problems.append(f"{d.name}/{f.name}: number {number} is also {d.name}/{numbers[number]}")
                continue
            numbers[number] = f.name
            m = Migration(d.name, f.name, f.read_text(encoding="utf-8"))
            problems.extend(check_text(m))
            files.append(m)
        folders[d.name] = files
    if problems:
        raise RuleError(problems)
    return folders


def placeholders(text: str) -> list[str]:
    return sorted(set(PLACEHOLDER.findall(text)))


def missing_vars(m: Migration, env: Mapping[str, str]) -> list[str]:
    return [f"MIG_{name}" for name in placeholders(m.text) if f"MIG_{name}" not in env]


def fill(m: Migration, env: Mapping[str, str]) -> str:
    """The text to send: each `{{NAME}}` replaced by the environment's `MIG_NAME`."""
    missing = missing_vars(m, env)
    if missing:
        raise RuleError([f"{m.path}: set {', '.join(missing)}"])
    return PLACEHOLDER.sub(lambda match: env[f"MIG_{match.group(1)}"], m.text)


def pending(folder: str, files: Sequence[Migration], applied: Mapping[str, str]) -> list[Migration]:
    """The files still to apply, after checking them against the folder's history.

    `applied` maps each recorded file name to its SHA-256. Refuses (RuleError):
    a recorded file missing from disk (#19), an applied file whose text changed,
    and an unapplied file that sorts before the newest applied one (#15).
    """
    problems = []
    on_disk = {m.name: m for m in files}
    for name in sorted(applied):
        if name not in on_disk:
            problems.append(f"{folder}/{name}: applied, but missing from disk (deleted or renamed)")
        elif on_disk[name].sha256 != applied[name]:
            problems.append(f"{folder}/{name}: changed since it was applied; add a new file instead")
    newest = max(applied, default="")
    todo = [m for m in files if m.name not in applied]
    for m in todo:
        if m.name < newest:
            problems.append(f"{m.path}: sorts before {newest}, already applied; renumber it after the newest")
    if problems:
        raise RuleError(problems)
    return todo


def top_level_ddl(rows: Sequence[tuple]) -> list[str]:
    """The top-level DDL statements among one session's logged DDL events.

    Each row is (id, phase, event, obj_type, obj_owner, obj_name, statement), with
    phase 'before' or 'after', in id order. Each AFTER is paired with the latest
    open BEFORE of the same statement; a BEFORE never closed (a failed DDL, or an
    IF NOT EXISTS with nothing to do) is dropped. A pair inside another pair is
    Oracle's own recursive DDL (an implicit index, a cascade's drops), so only the
    pairs not nested in another are counted (migrations spike, check 8).
    """
    open_: list[tuple[int, tuple]] = []
    pairs: list[tuple[int, int, str]] = []
    for id_, phase, *key in rows:
        key = tuple(key)
        if phase == "before":
            open_.append((id_, key))
            continue
        for k in range(len(open_) - 1, -1, -1):
            if open_[k][1] == key:
                pairs.append((open_.pop(k)[0], id_, key[-1]))
                break
    top = [p for p in pairs if not any(q[0] < p[0] and p[1] < q[1] for q in pairs)]
    return [statement for _, _, statement in sorted(top)]
