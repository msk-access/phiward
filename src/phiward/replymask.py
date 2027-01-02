"""What the Grep and Glob tools and MCP servers give back, masked before Claude Code sends it.

`install` runs `phiward hook claude` on these replies too (PostToolUse); its answer takes the place of
the reply (`updatedToolOutput`), in the same shape. The rules are those of the shell's output
(`sanitize.text_sanitizer`). A text inside a JSON reply is read by its own lines: a tool that returns
a text gives `{"result": "<the text>"}`. When the reply cannot be checked, a note takes its place.

Claude Code lets no hook of a settings file change a reply that is an error: a small plugin runs the same
hook on it (`replymod`). When the hook itself is stopped or runs out of its time, Claude Code sends the reply as it was: so
the masking has a shorter time of its own, also inside one long line."""

import json
import os
import re
import signal
from typing import Any, Callable, Dict, List, Optional, TextIO

SECONDS = 7.0  # of the hook's 10
NOT_SHOWN = ("[phiward: this reply could not be checked for identifiers, so it is not shown. The operator runs "
             "`phiward doctor` in a terminal.]")


_JSON_TEXT = re.compile(r'"[^"\\]*(?:\\.[^"\\]*)+"')  # with an escape in it: without, its line is enough


class _Late(BaseException):
    """The time is over (no `except Exception` on the way holds it)."""


def _late(*_a: Any) -> None:
    raise _Late


def _each(value: Any, shown: Callable[[str], str]) -> Any:
    """`value` with each text in it as `shown` gives it; not what names a shape, nor an image."""
    if isinstance(value, str):
        return shown(value)
    if isinstance(value, list):
        return [_each(v, shown) for v in value]
    if isinstance(value, dict) and value.get("type") != "base64":
        return {k: v if k in ("type", "mode") else _each(v, shown) for k, v in value.items()}
    return value


def _masked(payload: Dict[str, Any]) -> Any:
    from phiward import config, inventory, sanitize, shellmask, tablefiles
    cwd = payload.get("cwd") or os.getcwd()
    san = sanitize.text_sanitizer(config.load(cwd))
    inp: Any = payload.get("tool_input")
    said: List[str] = []
    if payload.get("tool_name") in ("Grep", "Glob"):  # its patterns may name each file of the project
        inp = inp.get("path") if isinstance(inp, dict) else None
    _each(inp, lambda text: said.extend((text, *tablefiles.words(text))) or text)
    files = tablefiles.Files([w for w in said if len(w) < 4096], cwd)

    def inside(m: "re.Match[str]") -> str:
        text = json.loads(m.group())
        new = shown(text)
        return m.group() if new == text else json.dumps(new, ensure_ascii=False)

    def shown(text: str) -> str:
        if text.lstrip()[:1] in ("{", "["):
            try:
                json.loads(text)
            except ValueError:
                pass
            else:
                table = sanitize.TextTable(san, files=files)
                new = by_line(_JSON_TEXT.sub(inside, text), table)
                # the names of a table's columns stand below its rows: read it once more, as one line
                return by_line(re.sub(r"\s*\n\s*", " ", new)) if table.late else new
        return by_line(text)

    def by_line(text: str, table: Optional[sanitize.TextTable] = None) -> str:
        lines, out = sanitize.Lines(table or sanitize.TextTable(san, files=files)), []
        for line in re.split(r"(?<=\n)", text):
            body = line.rstrip("\r\n")
            out += lines.feed(body, line) if len(body) <= shellmask.MAX_LINE else \
                lines.rest() + [(line, body, sanitize.WITHHELD)]
        return "".join(line if new in (body, inventory.unfolded(body)) else new + line[len(body):]
                       for line, body, new in out + lines.rest())
    return _each(payload["tool_response"], shown)


def in_time(step: Callable[[], Any], failed: Callable[[str], Any]) -> Any:
    """`step()`, or `failed(why)` when it fails or takes more than SECONDS."""
    signal.signal(signal.SIGALRM, _late)
    try:
        # again each half second: the work may lose one in an error of its own
        signal.setitimer(signal.ITIMER_REAL, SECONDS, 0.5)
        try:
            return step()
        finally:
            signal.setitimer(signal.ITIMER_REAL, 0)
    except _Late:
        signal.setitimer(signal.ITIMER_REAL, 0)
        return failed(f"it takes more than {SECONDS:g} seconds")
    except Exception as exc:  # noqa: BLE001 - fail closed on anything
        return failed(type(exc).__name__)


def answer(payload: Dict[str, Any], fout: TextIO) -> int:
    """The PostToolUse hook: write the masked reply, or nothing when there is nothing to mask."""
    reply = payload.get("tool_response")
    blocks = isinstance(reply, list) and all(isinstance(b, dict) and "type" in b for b in reply)
    if isinstance(reply, (dict, list)) and not blocks and str(payload.get("tool_name")).startswith("mcp__"):
        # Claude Code 2.1.327 gives an answer with fields as its JSON text. Were it the object, each value would be
        # read without its key
        reply = payload["tool_response"] = json.dumps(reply, ensure_ascii=False)
    new = in_time(lambda: _masked(payload), lambda _why: _each(reply, lambda _text: NOT_SHOWN))
    if new != reply:
        fout.write(json.dumps({"hookSpecificOutput": {"hookEventName": "PostToolUse",
                                                      "updatedToolOutput": new}}) + "\n")
    return 0
