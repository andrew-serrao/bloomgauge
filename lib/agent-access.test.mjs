import test from "node:test";
import assert from "node:assert/strict";
import { readAgentAccess } from "./agent-access.ts";

test("reads the Mac answer and drops a command that is not the bundled server", () => {
  assert.equal(readAgentAccess(null), null);
  assert.equal(readAgentAccess({ enabled: "yes" }), null);
  assert.deepEqual(readAgentAccess({ enabled: false, command: "rm -rf /" }), {
    enabled: false,
    command: null,
  });
  const command =
    'claude mcp add bloomgauge -- "/a/python3" -I -B "/a/agent_mcp.py"';
  assert.deepEqual(readAgentAccess({ enabled: true, command, keyPath: "/x" }), {
    enabled: true,
    command,
  });
});
