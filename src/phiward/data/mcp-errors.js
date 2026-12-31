// phiward: an error reply of an MCP server, Grep or Glob, masked before Claude Code keeps and sends it.
// Claude Code lets no hook of a settings file change an error, so this module does. It runs the
// program of the PostToolUse hook, `phiward hook claude`, on the text. When that fails, a note takes
// the place of the text. `phiward install` and `phiward launch` write this file (replymod.py).
const COMMAND = null
const TOOLS = /^(Grep|Glob|ReadMcpResourceTool|ListMcpResourcesTool|mcp__.*)$/
const NOT_SHOWN = "[phiward: this reply could not be checked for identifiers, so it is not shown. The operator runs `phiward doctor` in a terminal.]"

const isError = (block) => block.type === 'tool_result' && block.is_error
const withBlocks = (e, content) => ({ ...e, message: { ...e.message, content } })

export function register(on) {
  on('session.append', { door: 'tool-result' }, async ($, e, next) => {
    const tool = e.origin && e.origin.tool
    if (!TOOLS.test(tool) || !e.message.content.some(isError)) return next(e)
    const command = COMMAND || [`${$.plugin.root}/hooks/clean-exec.sh`, 'phiward', 'hook', 'claude']
    const masked = async (block) => {
      const stdin = JSON.stringify({ hook_event_name: 'PostToolUse', tool_name: tool, tool_input: {}, tool_response: block.content })
      const ran = await $.process.run(command, { stdin, timeoutMs: 10000 })
      if (ran.exitCode !== 0) throw new Error(`phiward hook claude: exit ${ran.exitCode}`)
      // it writes nothing when there is nothing to mask
      return ran.stdout.trim() ? { ...block, content: JSON.parse(ran.stdout).hookSpecificOutput.updatedToolOutput } : block
    }
    return next(withBlocks(e, await Promise.all(e.message.content.map((b) => isError(b) ? masked(b) : b))))
  }).catch(($, e, next) => next(withBlocks(e, e.message.content.map((b) => isError(b) ? { ...b, content: NOT_SHOWN } : b))))
}
