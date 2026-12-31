# The decision log: what phiward refused

- **For:** an operator, or a reviewer who wants evidence of what phiward did.
- **You will have:** where the log is, what one entry holds and what it never holds, what is
  not in it, and a second source: Claude Code's own export of its permission decisions.

## Where it is

phiward writes one line for each refusal, and for each gateway request the broker ran, to
`decisions.jsonl` in the broker's log folder:

- macOS: `~/Library/Logs/phiward/decisions.jsonl`
- Linux: `~/.local/state/phiward/decisions.jsonl`

The folder is on phiward's hidden list. In Mode A the agent's file tools and its sandboxed shell
cannot read or write it. Under `phiward launch` the session's view hides it. The folder is
made 0700 and the file 0600.

## What one entry holds

One JSON object on one line, for example:

```json
{"time": "2026-12-11T14:05:09-05:00", "layer": "hook", "decision": "deny", "rule": "protected-paths"}
```

| Field | What it holds |
|---|---|
| `time` | The local time, with its offset from UTC, to the second |
| `layer` | `hook`, `prompt_scan`, `broker` or `launch_proxy` |
| `decision` | hook: `deny` or `ask`; prompt scan: `block`; broker: `refuse`, `ran` or `failed`; proxy: `refuse`; any layer: `rotated` |
| `rule` | What decided, from a fixed list for each layer (below) |
| `exit` | Only for the broker's `ran`: the exit status `run` or `copy` reported |

The rules:

| Layer | Rules |
|---|---|
| `hook` | `protected-paths` (the guard), `identifier` (a file that Read or Edit may not open), `picture` (a picture or a PDF that Read would open: asked or refused), `error` (the hook could not decide, so it refused) |
| `prompt_scan` | `protected` (a path below a root), `identifier` (a pack or a pattern of yours matched), `withheld` (text the sanitizer withholds), `picture` (a pasted picture or PDF, with `[sanitize] pictures = "block"`), `unchecked` (the check could not run, or the prompt was too long); several are joined with `+` |
| `broker` | `output_exists`, `gateway_unavailable`, `busy`, `bad_request`, `unapproved_programs`, `masking_check`, `config_changed`, `code_changed`, `cancelled`, `error`, and `run` or `copy` for a request it handed to `run` or `copy` (`ran`) |
| `launch_proxy` | `not_listed` (not in `[network] allowed_domains`), `no_resolve`, `own_address`, `local`, `not_public`, `private`, `translated`, `not_an_address`, `no_own_addresses` |
| any layer | `size_limit`, on the `rotated` line that starts a new file |

## What it never holds

No path, no file name, no host, no word of a prompt or a command, and no text from your config.
The writer takes only the fields above. A rule that is not on its layer's list is written as
`other`. A pattern of yours is logged as `identifier`, never by its placeholder.

## What is not in it

- **Allows.** An allowed tool call or prompt adds no line. Claude Code's export (below) has
  every decision.
- **The hook and the prompt scan under `phiward launch`.** They run inside the session's kernel
  profile, which may not write the log folder, so they write nothing. Under `launch` the log
  has the broker's and the proxy's lines. phiward does not log the kernel's own refusals.
- **Which check refused inside a gateway command.** `ran` means the broker handed the request
  to `run` or `copy`, not that the command ran. A command they refused shows as `ran` with its
  exit status (for example 2, 3 or 127).
- **The proxy's refusals of a request it cannot use:** a wrong token (407), a method other than
  CONNECT (405), a request it cannot read (400), too many connections at once (503). They name
  no target.
- **Refusals made before phiward runs,** for example by Claude Code's own deny rules and its
  sandbox.

## Its size

At 10 MiB the file moves to `decisions.jsonl.1`, which replaces the older one, and the new file
starts with a `rotated` line. So the log holds up to about 20 MiB. An agent that causes many
refusals on purpose (on the order of 100,000) can push older lines out. The log is evidence of what
happened, not a record that cannot be lost.

## When it cannot be written

The decision does not change: a refusal is still a refusal. Nothing is written anywhere else,
and the agent sees no message. `phiward doctor`, run in your own terminal, prints a `WARNING`
with the step when the folder is a link, is not yours, cannot be written by you, or others can
write it, or when the file is not a plain file of yours that only you can write. Inside an
agent's sandbox the folder cannot be read, so run doctor in your own terminal.

When the older file (`decisions.jsonl.1`) is a folder, the log cannot move to it at 10 MiB, and
from then on nothing is recorded. (A file or a link there is replaced by the move.) doctor names the
older file's full path on your system and the step: look at it, then move it away, for example
on macOS `mv ~/Library/Logs/phiward/decisions.jsonl.1 ~/Library/Logs/phiward/decisions.jsonl.1.old-20261212`
(on Linux the folder is `~/.local/state/phiward`).

The hook and the prompt scan write the line after their decision is given. On a home folder
that hangs (a stuck network file system), that write can hang too, until Claude Code's hook
timeout. The hook reads its config from the home folder before it decides, so this adds no new
kind of wait. The broker and the launch proxy send their answer first, and the broker writes its
lines from a thread of its own: a slow log holds back no answer. When 1,000 of the broker's
lines wait, it drops the next ones. When it stops, it writes the lines that wait, for at most
two seconds.

A full disk can cut a line short. The next line starts on a line of its own, so only the cut
line is lost; `jq -R 'fromjson? | ...'` reads past it.

## How to read it

In your own terminal (the agent cannot read it):

```sh
tail -n 20 ~/Library/Logs/phiward/decisions.jsonl
jq -r '[.time, .layer, .decision, .rule] | @tsv' ~/.local/state/phiward/decisions.jsonl
jq -r '"\(.layer) \(.decision) \(.rule)"' ~/Library/Logs/phiward/decisions.jsonl | sort | uniq -c
```

## The broker's log

The broker also keeps its own text log, `broker.log`, in the same folder. Each line starts with
`[broker YYYY-MM-DD HH:MM:SS]`. It holds the real exit status and the counts of each request,
never a path or a word of the request. When it is over 50 MiB at the start of a broker whose
output (stderr) goes to that file (the login service's, or one you started that way), it moves
to `broker.log.1` (replacing the older one), and the first line of the new log says so. A broker
whose output goes elsewhere leaves it alone.

## A second source: Claude Code's OpenTelemetry export

Claude Code can export its own events with OpenTelemetry
([its monitoring page](https://code.claude.com/docs/en/monitoring-usage)). Its
`claude_code.tool_decision` event is logged for each permission decision on a tool call. It
holds:

- `decision`: `accept` or `reject`;
- `source`: where the decision came from: `hook` (a `PreToolUse` or `PermissionRequest` hook,
  such as phiward's), `config` (settings, rules, the permission mode and others),
  `user_permanent`, `user_temporary`, `user_abort` or `user_reject`;
- `tool_name`, `tool_use_id` (the one Claude Code passes to hooks), and the standard
  attributes of every event.

No attribute of this event names the rule or the setting that refused the call. phiward's log
has the rule; Claude Code's export has every decision, allows included.

The prompt scan's blocks are not `tool_decision` events: a prompt is not a tool call. The page
says a hook's decision has `source: hook`; phiward has not measured this for its own refusal
(exit 2 from the hook).

**Before you turn it on, know what it sends to your collector.** The standard attributes include
your account details (for example `user.email`, `organization.id` and account IDs) and, from the
desktop app, the workspace folders you chose (`workspace.host_paths`): a folder name can name a
project or a person. These
settings, off by default, add content: `OTEL_LOG_TOOL_DETAILS` (Bash commands, MCP server and
tool names, tool input), `OTEL_LOG_USER_PROMPTS` (prompt text), `OTEL_LOG_ASSISTANT_RESPONSES`
(the model's replies), `OTEL_LOG_TOOL_CONTENT` (tool output, with tracing) and
`OTEL_LOG_RAW_API_BODIES` (the whole requests and responses). Commands, prompts and output can
hold protected data. Leave them all off, and send the export only to a collector your
institution runs for this data.

To turn it on, set, for example in your own shell or in managed settings:

```sh
export CLAUDE_CODE_ENABLE_TELEMETRY=1
export OTEL_LOGS_EXPORTER=otlp
export OTEL_EXPORTER_OTLP_PROTOCOL=grpc
export OTEL_EXPORTER_OTLP_ENDPOINT=http://localhost:4317
```

The monitoring page gives every setting, and how an administrator sets them for everyone.
