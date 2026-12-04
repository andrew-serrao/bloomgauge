// More › Settings › Your own agent (native/agent_access.py, native/agent_mcp.py): one switch,
// off by default and on the Mac only. On, the bundled MCP server may make the phone's few
// changes for the owner's own agent (Claude Code and others); reading works either way. This
// file is the row's words and the reading of GET /api/agent-access. No imports, so node's test
// runner loads it.

export const AGENT_ACCESS_PATH = "/api/agent-access";
export const AGENT_ACCESS_ACTION = "agent-access";
/** native/agent_access.py CHANGES_PER_HOUR */
export const AGENT_CHANGES_PER_HOUR = 2;

export const agentAccessCopy = {
  title: "Let your agent make changes",
  /** Under the switch while it is off. */
  off: "Claude Code or another AI agent on this Mac can read BloomGauge. Turn this on to let it also turn the Manager on or off, run Recommended, pick a model or restart Darkbloom.",
  /** Under the switch while it is on. */
  on: `On. At most ${AGENT_CHANGES_PER_HOUR} switches or restarts an hour, and each change shows in the Activity log.`,
  commandLabel: "Add BloomGauge to Claude Code",
  copy: "Copy",
  copied: "Copied",
  note: "Your agent sends what it reads to its own AI provider.",
  notSaved: "Could not save. Try again.",
  selected: "The command is selected. Copy it from the box.",
} as const;

export type AgentAccess = {
  enabled: boolean;
  /** The line that adds the bundled server to Claude Code. */
  command: string | null;
};

/** GET /api/agent-access's answer, or null when it isn't one (the phone gets a 404). */
export function readAgentAccess(value: unknown): AgentAccess | null {
  if (!value || typeof value !== "object" || Array.isArray(value)) return null;
  const v = value as Record<string, unknown>;
  if (typeof v.enabled !== "boolean") return null;
  const command =
    typeof v.command === "string" &&
    v.command.startsWith("claude mcp add bloomgauge -- ")
      ? v.command
      : null;
  return { enabled: v.enabled, command };
}
