# Use KBeacon from your coding agent

Start with the [recorded demo](QUICKSTART.md) so the agent sees only fixture data. Check your client's data retention settings before granting tool access. KBeacon only reads evidence, but a connected client can transmit what it reads or perform other actions with its own tools.

## Configure stdio

Run one of these commands in the environment that has KBeacon installed. Each prints a snippet for review. The command leaves client files untouched.

```sh
roslens mcp install --client claude-code
roslens mcp install --client claude-desktop
roslens mcp install --client cursor
roslens mcp install --client vscode
roslens mcp install --client codex
```

Use the printed registration command for Claude Code. Merge JSON into Claude Desktop's `claude_desktop_config.json`, Cursor's `.cursor/mcp.json` or VS Code's `.vscode/mcp.json`. For Codex, add the TOML table to `~/.codex/config.toml`. Preserve other servers. If the client has a different PATH, use the absolute executable path. Restart or refresh the client, then check its tool list. Client formats can change, so confirm the snippet with the version you use.

For example, this Codex entry pins the recording used below.

```toml
[mcp_servers.roslens]
command = "roslens"
args = ["mcp", "--source", "qos_001"]
```

For JSON, replace the generated arguments with `["mcp", "--source", "qos_001"]`. For Claude Code the corresponding command is `claude mcp add --transport stdio roslens -- roslens mcp --source qos_001`.

## One-minute demo script

The timing is a presentation plan. Client response times vary.

| Time | Action | What to check |
| --- | --- | --- |
| 0–10 s | Run `roslens demo --no-open` in a terminal and keep it running. | The diagnostic API is on loopback port 7777. |
| 10–20 s | Ask “My subscriber gets nothing on /fixture_qos. Read KBeacon findings and compare the endpoint policies. Cite the rule and evidence. Do not edit anything.” | Authorize only the necessary KBeacon reads. |
| 20–35 s | Inspect `lens_get_findings` with `{}`. | Look for [QOS-001](rules/QOS-001.md) on `/fixture_qos`. |
| 35–50 s | Inspect `lens_get_qos_report` with `{"topic":"/fixture_qos"}`. | Compare the publisher and subscription reliability fields. |
| 50–60 s | Check the answer against the recorded endpoints. Stop the demo with Ctrl+C. | The publisher offers best effort. The subscriber requests reliable delivery. The offered policy cannot satisfy the request. |

Choose a reliability policy that fits the application before changing either endpoint. To diagnose a live graph, start `roslens up` and update the source argument to match the selected observer. If the finding is missing, verify the source and topic before drawing conclusions.

## Streamable HTTP

With the diagnostic server running, start a separate MCP listener.

```sh
roslens mcp --transport streamable-http --source qos_001
```

Point a local client at `http://127.0.0.1:8000/mcp`. Change the listener with `--host` and `--port`. The upstream diagnostic API uses `--server` instead. To require a bearer token, supply `ROSLENS_MCP_TOKEN` through a secret manager to the server and configure a matching authorization header in the client. Keep this token separate from the upstream API's `ROSLENS_ACCESS_TOKEN`.

Prefer a loopback listener with an SSH tunnel for remote access. Binding to a specific non-loopback IP requires a token. Wildcard binds are rejected. This listener serves plain HTTP, so protect any off-host hop with encrypted transport. Review the [threat model](THREAT_MODEL.md) before sharing any observations.
