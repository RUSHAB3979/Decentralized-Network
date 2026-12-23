"""Launch profiles: the only applications a session can start.

The orchestrator sends a title id and nothing else. Which program that means is
decided by a file the machine's owner writes here, so a compromised or malicious
orchestrator cannot make this machine run a command.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from pathlib import Path

from agent import identity

FILENAME = "launch_profiles.json"
STREAM_TEST = "stream-test"
_ID = re.compile(r"[a-z0-9][a-z0-9-]{1,63}")


@dataclass(frozen=True)
class Profile:
    title_id: str
    # None for the built-in test picture, which starts no program.
    executable: Path | None = None
    arguments: tuple[str, ...] = ()


def load() -> dict[str, Profile]:
    """Usable profiles by title id. A bad entry is skipped and reported.

    One typo must not take every other title offline, and an entry whose program
    is missing must not be advertised: customers would be sent to a machine that
    cannot start anything.
    """
    found = {STREAM_TEST: Profile(STREAM_TEST)}
    path = identity.state_dir() / FILENAME
    try:
        entries = json.loads(path.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return found
    except (OSError, ValueError) as exc:
        print(f"[sessions] {FILENAME} cannot be read ({type(exc).__name__}); offering the stream test only")
        return found
    if not isinstance(entries, dict):
        print(f"[sessions] {FILENAME} must be an object of title ids")
        return found
    for title_id, entry in entries.items():
        problem = _problem(title_id, entry)
        if problem:
            print(f"[sessions] skipping launch profile {title_id!r}: {problem}")
            continue
        found[title_id] = Profile(title_id, Path(entry["executable"]), tuple(entry.get("arguments", [])))
    return found


def _problem(title_id: str, entry: object) -> str | None:
    if not _ID.fullmatch(title_id) or title_id == STREAM_TEST:
        return "the id is not valid"
    if not isinstance(entry, dict) or not isinstance(entry.get("executable"), str):
        return "it needs an 'executable' path"
    if set(entry) - {"executable", "arguments"}:
        return "it has unknown settings"
    arguments = entry.get("arguments", [])
    if not isinstance(arguments, list) or not all(isinstance(a, str) for a in arguments):
        return "'arguments' must be a list of text"
    executable = Path(entry["executable"])
    if not executable.is_absolute() or not executable.is_file():
        return "the program was not found at that full path"
    return None
