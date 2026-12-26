# Use BloomGauge from your own agent (MCP)

BloomGauge ships a small MCP server, `agent_mcp.py`, inside the app. Claude Code, Claude Desktop, Cursor and other MCP clients can use it to read the same figures the BloomGauge window shows, and, once you allow it, to make the same few changes your phone can. It runs on your Mac only and talks only to the BloomGauge app on that Mac (127.0.0.1, port 8765).

Reading works as soon as it is set up. Changes need **More › Settings › Let your agent make changes** turned on in the BloomGauge window. That setting is off by default, can only be turned on or off in the window, and is never available from the phone.

BloomGauge must be open for the tools to answer.

## Set up

Claude Code:

```sh
claude mcp add bloomgauge -- "/Applications/BloomGauge.app/Contents/Resources/python/bin/python3" -I -B "/Applications/BloomGauge.app/Contents/Resources/agent_mcp.py"
```

Claude Desktop, Cursor and other clients take the same command in their MCP settings file:

```json
{
  "mcpServers": {
    "bloomgauge": {
      "command": "/Applications/BloomGauge.app/Contents/Resources/python/bin/python3",
      "args": ["-I", "-B", "/Applications/BloomGauge.app/Contents/Resources/agent_mcp.py"]
    }
  }
}
```

It uses the Python that comes with BloomGauge, so nothing else needs installing. If BloomGauge lives somewhere other than `/Applications`, change both paths.

## Tools

| Tool | What it reads |
|---|---|
| `get_status` | The menu bar glance: what is serving, whether it is earning, recent pay |
| `get_this_mac` | Chip, memory, Darkbloom state, serving health |
| `get_expected_pay` | Expected pay per hour for each model right now, with each estimate's source |
| `get_manager` | Manager mode, the served model, the Recommended pick, any switch in progress |
| `get_earnings` | Earnings per day (`days`, 1 to 90, default 7) |
| `get_network` | Darkbloom prices per token and each model's last day of demand |
| `get_activity_log` | This Mac's Activity log (`limit`, `kind`) |
| `get_alerts` | BloomGauge alerts and demand alerts |
| `get_sandbox` | The Darkbloom Sandbox: state, job slots, any stuck slot, whether it repairs itself, recent pay. Read only: the agent cannot pause, repair or change slots |

Expected pay is an estimate, not a promise.

With **Let your agent make changes** on:

| Tool | What it changes |
|---|---|
| `set_manager` | The Manager on or off (`on`), as the Manager switch does |
| `run_recommended` | Run the Recommended model instead of your own pick |
| `pick_model` | Switch to a model of your choosing (`model`), optionally as a trial (`trial_hours` 1, 2 or 4) |
| `restart_darkbloom` | A normal Darkbloom restart, through the same restart budget as Restart Darkbloom in the window |

Every change goes through the same checks as the window's. A switch or restart costs about 2 unpaid minutes while Darkbloom restarts, so agents get at most 2 switches or restarts an hour and 6 Manager changes an hour. Each change shows in the Activity log as "Your agent asked: …". Agents can never stop serving, force a restart, install or remove Darkbloom, or change phone access, sharing, support or updates.

## Privacy

The server sends nothing off your Mac. Your agent, though, passes what it reads to its own AI provider, as it does with anything else you show it. The answers include this Mac's earnings, models and an installation ID.

## For developers

- Every read is a `GET` to a fixed list of routes (`ROUTES` in `native/agent_mcp.py`). Changes on the Mac listener need the app window's session cookie (`docs/LOCAL_API_AUTH.md`), which this server does not have.
- With agents on, the app keeps a random key in `agent-key` next to its history (mode 0600, readable by this Mac account only; deleted when turned off). The server sends it as `X-Bloom-Agent`. `native/agent_access.py` accepts it in place of the cookie only for the actions in `ALLOWED`, never with an `Origin` or a cookie (so not from a web page), never on the phone listener, and within its hourly limits. `WRITES` in `native/agent_mcp.py` is the server's own copy of that list.
- `BLOOMGAUGE_PORT` overrides the port (tests, setup preview).
- Tests: `python3 -m unittest test_agent_mcp test_agent_access` from `native/`.
