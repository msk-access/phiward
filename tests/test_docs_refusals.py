"""docs/refusals.md quotes each refusal whose step this page documents, as the code says it, so
the docs and the messages stay in step. Backticks and line breaks are not compared."""

import re
from pathlib import Path

from phiward import carryover, config, copying, doctor, fasthook, filecheck, netproxy, session_note, wholetool
from phiward.guards import protected_paths

PAGE = Path(__file__).resolve().parents[1] / "docs" / "refusals.md"


def _plain(text: str) -> str:
    return re.sub(r"\s+", " ", text.replace("`", "")).strip()


MESSAGES = {
    "hook, a file with an identifier": filecheck.NOT_OPENED.split(". ")[0],
    "hook, a plain grep": filecheck.PIPE.split(". ")[1],
    "hook, a stored conversation": protected_paths.STORED.split(". ")[0],
    "hook, another session's temporary files": protected_paths.TEMP.split(". ")[0],
    "hook, saved output with an identifier": filecheck.LESS.split(": ")[1],
    "launch, no protected paths": wholetool.NO_PATHS,
    "launch, a wrapper": wholetool.CLAUDE_STEP,
    "launch, `--` on Linux": wholetool.DASH_DASH,
    "launch, a project folder": wholetool.PROJECT_STEP.split("{}")[1],
    "launch, a protected path": wholetool.PROTECTED_STEP,
    "launch, a link": wholetool.LINK_STEP.split("{}")[1],
    "launch, a .git link": wholetool.GIT_DOT_LINK.split("{}")[1].strip(" ,:"),
    "launch, a git control entry link": wholetool.GIT_ENTRY_LINK.split("{}")[1].strip(" ,:"),
    "launch, a gitdir through a link": wholetool.GIT_DIR_LINK.split("{}")[2].strip(" ,:"),
    "launch, a .git file that names no git folder":
        wholetool.GIT_DIR_NONE.split("{}")[2].strip(" ,:"),
    "launch, a link chain in git": wholetool.GIT_LINK_CHAIN.split("{}")[2].strip(" ,:"),
    "launch, a hook with a second name": wholetool.GIT_HOOK_NAMES.split("{}")[1].strip(" ,:"),
    "launch, a folder in modules past the limit":
        wholetool.GIT_MODULES_MOVE.split("{}")[0].strip(" ,:"),
    "launch, its commondir": wholetool.COMMONDIR_WHY.split(",")[0],
    "launch, its commondir, core.bare": wholetool.COMMONDIR_BARE_STEP,
    "launch, its commondir, core.worktree": wholetool.COMMONDIR_TREE_STEP,
    "launch, its commondir, reftable": wholetool.COMMONDIR_REFTABLE_STEP,
    "launch, its commondir, an uncertain config": wholetool.COMMONDIR_UNREAD.split("{}")[0],
    "launch, its commondir, other refs": wholetool.COMMONDIR_REFS.split(" {}")[0],
    "launch, its commondir, a line": wholetool.COMMONDIR_LINE.split("; ")[1],
    "launch, its commondir, a boolean": wholetool.COMMONDIR_BOOL.split("; ")[1],
    "launch, its commondir, no value": wholetool.COMMONDIR_NO_VALUE.split("; ")[1],
    "launch, its commondir, no config file": wholetool.COMMONDIR_NO_FILE.split("read, ")[1],
    "launch, a gateway program": wholetool.COMMAND_STEP.split("{} ")[1],
    "launch, a gateway program it cannot look at": wholetool.COMMAND_LOOK.split("{}, ")[1],
    "launch, a folder of the broker's PATH": wholetool.BROKER_PATH_STEP.split("({}): ")[1]
    .split("; ")[0],
    "launch, a PATH of the broker running here": wholetool.PATH_STEPS["here"][1],
    "launch, a PATH of the login service": wholetool.PATH_STEPS["service"][1],
    "launch, a PATH of this shell": wholetool.PATH_STEPS["shell"][1],
    "launch, a PATH folder it cannot look at": wholetool.PATH_LOOK.split("{}, ")[2].split(": ")[0],
    "launch, a broker on another host": wholetool.OTHER_HOST_NOTE,
    "launch, a link in a folder of the broker's PATH": wholetool.PATH_LINK.split("({}): ")[1],
    "launch, a link in a folder of the broker's PATH it cannot follow":
        wholetool.PATH_LINK_LOOK.split("{}, ")[2].split(": ")[0],
    "launch, a login service file it cannot read": wholetool.SERVICE_UNREAD.split("; ", 1)[1],
    "launch, a [launch] write_to folder": wholetool.WRITE_TO_STEP.split("{}")[2],
    "launch, PHIWARD_SPOOL": wholetool.SPOOL_STEP.split("{}")[2],
    "launch, a trusted settings.json": carryover.SETTINGS_STEP.format(
        name="settings.json", tool="claude"),
    "launch, a trusted .claude.json": carryover.MAIN_STEP.format(
        name=".claude.json", tool="claude"),
    "carryover add, a .claude.json changed on disk": carryover.CHANGED_STEP.format(path="PATH"),
    "proxy, plain HTTP": netproxy.ONLY_CONNECT,
    "copy out of a root": copying.NOT_IN_ROOT,
    "a write place, HOME on PATH": config.PATH_HOME.split("; ")[1],
    "a write place, an unknown PATH entry": config.PATH_UNKNOWN.split(", so ")[1],
    "doctor, read-only files under launch": doctor.RUNS_LATER_NOTE,
    "launch, a refused write to a file that runs later": fasthook.LATER_STEP.split("{}")[1],
    "doctor, package caches": doctor.CACHE_NOTE,
    "session note, limits": session_note.LIMITS_GIT,
}


def test_the_page_quotes_each_message():
    page = _plain(PAGE.read_text(encoding="utf-8"))
    missing = [k for k, v in MESSAGES.items() if _plain(v) not in page]
    assert not missing, missing


def test_the_path_entry_names_each_way_off_path():
    page = PAGE.read_text(encoding="utf-8")
    assert "deactivate" in page and "off PATH" in page and "direnv deny" in page


def test_the_page_is_linked_from_setup_and_the_site():
    assert "refusals.md" in (PAGE.parent / "setup.md").read_text(encoding="utf-8")
    assert "refusals.md" in (PAGE.parents[1] / "mkdocs.yml").read_text(encoding="utf-8")
