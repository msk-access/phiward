"""The small Claude Code plugin that masks an error reply of an MCP server, Grep or Glob.

Claude Code lets no hook of a settings file change a reply that is an error. A plugin can: its hooks
module (`data/mcp-errors.js`) sees each message before Claude Code keeps it, and runs the same
`phiward hook claude` on the error's text. phiward's own plugin holds the module. For the others,
`install` writes a plugin of that one module beside the settings file, in `skills/phiward-errors`
(Claude Code loads a plugin folder from there with no other setting), and `launch` puts it into the
session's config folder. The program it starts is the one of the settings' own hook on replies."""

import json
import os
import shlex
from typing import Any, Dict, List

NAME = "phiward-errors"
MODULE = "mcp-errors.js"


def command(settings: Dict[str, Any]) -> List[str]:
    """The program and arguments of phiward's hook on replies in `settings`; [] when there is none."""
    from phiward import install
    hooks = settings.get("hooks")
    for group in (hooks.get("PostToolUse") if isinstance(hooks, dict) else None) or []:
        for h in (group.get("hooks") or [] if isinstance(group, dict) and
                  group.get("matcher") == install.REPLIES else []):
            line = install._entry_text(h) if isinstance(h, dict) else ""
            if "hook claude" in line:
                return shlex.split(line)
    return []


def _module() -> str:
    from phiward import safeio
    return safeio.read_text(os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", MODULE), follow=True)


def _files(argv: List[str]) -> Dict[str, str]:
    """Each file of the plugin, by its place in the plugin's folder."""
    from phiward import __version__
    about = "phiward: masks the error replies of MCP servers, Grep and Glob"
    return {
        ".claude-plugin/plugin.json": json.dumps({"name": NAME, "version": __version__, "description": about,
                                                  "author": {"name": "MSK-ACCESS"}}, indent=2) + "\n",
        "hooks/hooks.json": json.dumps({"description": about, "modules": ["./" + MODULE]}, indent=2) + "\n",
        "hooks/" + MODULE: _module().replace("const COMMAND = null", "const COMMAND = " + json.dumps(argv), 1)}


def _holds(path: str, text: str) -> bool:
    from phiward import safeio
    try:
        return safeio.read_text(path) == text
    except (OSError, ValueError, safeio.UnsafeFile):
        return False


def write(folder: str, settings: Dict[str, Any]) -> str:
    """Write the plugin for `settings`, a settings file of `folder` (a file only when it differs).
    Its folder, or "" when the settings have no hook on replies."""
    from phiward import safeio
    argv = command(settings)
    if not argv:
        return ""
    top = os.path.join(folder, "skills", NAME)
    for rel, text in _files(argv).items():
        path = os.path.join(top, rel)
        if _holds(path, text):
            continue
        for d in (os.path.dirname(top), top, os.path.dirname(path)):  # each by itself: 0755 for each
            os.makedirs(d, mode=0o755, exist_ok=True)
        new = f"{path}.{os.getpid()}"
        safeio.write_new(new, text, mode=0o644)
        os.replace(new, path)
    return top


def _blocked(project: str, home: str) -> str:
    """The setting that keeps Claude Code from loading the plugin, or ""."""
    from phiward import claude_settings
    named = off = None
    for level, _path, data in claude_settings.levels(project, home):
        if not isinstance(data, dict):
            continue
        plugins = data.get("enabledPlugins")
        if named is None and isinstance(plugins, dict):
            named = plugins.get(NAME + "@skills-dir")
        off = data.get("disableAllHooks") if off is None else off
        if off is True:
            return f"disableAllHooks, {level} settings"
        if level != "managed":
            continue
        if data.get("allowManagedHooksOnly") is True:
            return "allowManagedHooksOnly in the managed settings"
        options = data.get("pluginConfigs")
        if any(isinstance(c, dict) and isinstance(c.get("options"), dict) and
               c["options"].get("allowManagedModsOnly") not in (None, False)
               for c in (options.values() if isinstance(options, dict) else [])):
            return "allowManagedModsOnly in the managed settings"
        if data.get("strictPluginOnlyCustomization"):
            return "strictPluginOnlyCustomization in the managed settings"
        here = {"source": "skills-dir"}
        known, blocked = data.get("strictKnownMarketplaces"), data.get("blockedMarketplaces")
        if isinstance(known, list) and here not in known:
            return "strictKnownMarketplaces in the managed settings"
        if isinstance(blocked, list) and here in blocked:
            return "blockedMarketplaces in the managed settings"
    return f"enabledPlugins, {NAME}@skills-dir" if named is False else ""


def report(project: str, home: str) -> str:
    """doctor's line: whether Claude Code masks the error replies."""
    from phiward import claude_settings, install, mcp_config
    why = _blocked(project, home)
    on, level = install.plugin_state(project, home)[:2]
    if on and (not why or level == "managed" and why.startswith("allowManaged")):
        roots = (mcp_config._plugin_roots(home, dict(os.environ), project, "phiward") or {}).get("phiward@phiward")
        if roots and all(_holds(os.path.join(root, "hooks", MODULE), _module()) for root in roots):
            return "  error replies of MCP servers are masked: yes (phiward's plugin)"
        return ("  WARNING: error replies of MCP servers are not masked: the installed copy of phiward's plugin is "
                "of another release, or not there. Run `claude plugin update phiward@phiward`.")
    if not why:
        for folder in (claude_settings.user_dir(home), os.path.join(project, ".claude")):
            argv = command(claude_settings.read_settings(os.path.join(folder, "settings.json"))[0] or {})
            if argv and all(_holds(os.path.join(folder, "skills", NAME, rel), text)
                            for rel, text in _files(argv).items()):
                return "  error replies of MCP servers are masked: yes"
        return (f"  WARNING: error replies of MCP servers are not masked: phiward's small plugin (skills/{NAME} beside "
                "the settings) is not there, or not as this phiward writes it. Run `(cd ~ && phiward install claude "
                "--user --write)`.")
    return (f"  WARNING: error replies of MCP servers are not masked: Claude Code does not load phiward's small "
            f"plugin ({why}).")
