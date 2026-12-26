# Local product threat model

KBeacon operates as the invoking developer. It observes the selected ROS graph, stores findings locally and can read workspace or recording data within explicitly configured roots. Commands that modify a workspace are opt-in and require an exact reviewed change. KBeacon is a development and diagnostics tool. It is not a safety-critical monitor and never actuates the robot.

| Boundary | Threat | Controls and verification |
| --- | --- | --- |
| ROS graph and agent relay | Untrusted ROS observations, node churn, oversized snapshots, cross-agent identity confusion | Passive collection, bounded sampling, schema validation, source binding and agent bearer authentication. Unknown endpoint fields provide no evidence of compatibility. [Agent/API checks](../packages/lens-server/tests/test_live.py) |
| Browser and HTTP | DNS rebinding, a cross-origin request, unauthenticated remote API use | Loopback bind by default, trusted Host boundaries on the installed server, separate remote access and relay credentials, same-origin checks on privileged routes. [Installed checks](../packages/lens-cli/tests/verify-pipx.sh) · [API controls](../packages/lens-server/tests/test_app.py) |
| Workspace and source | Path escape, symlink substitution, stale preview or write without explicit review | Confined source reads, protected globs, body and path limits, explicit workspace write opt-in and one-time approval tied to the exact bytes and origin. Undo verifies affected files before restoring. [Scaffold controls](../packages/lens-server/tests/test_scaffold_verify.py) |
| Bag and document inputs | Corruption, malformed encodings, unbounded records, content used as instructions | Bounded parsing, typed schema checks, local index and exact query ranges. The parser smoke test exercises mutated snapshots, custom rules, scaffold intent, XML/YAML launch files and bag metadata. [Parser smoke test](../fixtures/security/fuzz_parsers.py) · [Bag controls](../packages/lens-bags/tests/test_index.py) |
| Copilot and credentials | Unexpected data egress, injected instructions, fabricated robot facts, runaway usage | Local behavior by default. Reviewed terminal egress uses allowlisted facts and temporary references. Only known evidence can resolve into answers. The credential comes from the local environment or opt-in native keyring. Caps and acknowledgements gate egress. Embedding a provider behind HTTP requires a same-origin browser request or an authenticated client. [Provider controls](../packages/lens-server/tests/test_anthropic.py) · [HTTP origin tests](../packages/lens-server/tests/test_copilot.py) |
| Support handoff | Reporter includes private names, logs, machine identity, workspace paths or keys | The archive serializes only allowlisted platform fields and optional rule and observation counts. It stays on the machine that created it. [Support archive tests](../packages/lens-cli/tests/test_support_bundle.py) |
| Distribution | Tampered dependencies, mutable release inputs or exposed signing key | Locked dependencies, candidate manifest, separate signer key, CycloneDX inventories and offline rehearsal. [Dependency inventory](THIRD_PARTY.md) · [Candidate procedure](RELEASE_CANDIDATE.md) |

Assume the operating system session, an explicitly selected SDK or user-controlled installer, and the loaded ROS middleware are trusted to the degree they can access the user's files and credentials. Protect the host identity and use authenticated encrypted transport for remote diagnostics. Production signing-key ownership, native remote editor checks and safe external provider operation remain separate launch gates.

## Reproduction

```sh
uv run --locked python fixtures/security/fuzz_parsers.py --seed 2887
uv run --locked pytest packages/lens-server/tests/test_app.py \
  packages/lens-server/tests/test_copilot.py \
  packages/lens-server/tests/test_live.py packages/lens-server/tests/test_scaffold_verify.py \
  packages/lens-server/tests/test_bags.py packages/lens-cli/tests/test_support_bundle.py
```

The 1,536-case seeded run rejected 1,503 malformed inputs and accepted 33 parseable mutations across snapshot JSON, threshold YAML, scaffold intent, XML/YAML launch files and rosbag2 metadata. A second run with seed 4199 and 1,024 mutations per parser rejected 6,025 malformed inputs and accepted 119 parseable mutations. Every seed document still parsed. Unexpected exceptions propagate and fail the run. The targeted bag test also verifies that an invalid split filename or cyclic symlink returns a diagnosed error before any index is written.

The production dashboard SBOM reported license metadata for all 35 components. Its declarations were BSD-3-Clause, ISC, MIT and OFL-1.1. Python and external dependency license evidence is tracked in the inventory. [Dependency inventory](THIRD_PARTY.md)

## Coding agents and MCP

Treat every tool result and resource as untrusted data. A ROS publisher can place instructions in a log message or parameter value. Workspace symbols, recordings and topic names can also carry misleading text. The server warns clients during initialization and wraps log and parameter records under `untrusted_log` and `untrusted_parameter`. These labels help distinguish data from instructions. They cannot force another agent to ignore instructions.

Limit client permissions to the required reads. Never execute commands, follow links, reveal credentials or approve edits based on evidence text. Check the source, rule ID and observed endpoint fields independently. A read-only tool can still expose logs, paths and secrets to a third-party client. Review the client's model routing before connecting. Use the recording first.

The [MCP server](MCP.md) defaults to stdio. Its optional HTTP listener defaults to loopback, where other local processes may be able to read observations. Set a separate MCP bearer token on shared systems. On other interfaces the listener requires a token, restricts Host to the configured address and port, and rejects cross-origin browser requests. A token does not encrypt traffic. Use an encrypted tunnel with access controls. The stdio-only manifest preview requires an explicit workspace root and cannot apply a patch.

Run `uv run --locked pytest packages/lens-cli/tests/test_mcp_entry.py` to check the transport, simulated prompt injection and recorded subscriber scenario.

### Keyring boundary

Credential writes require the explicit loopback mode, matching request origin and local peer. The server bounds the raw request and returns no secret, including on validation failure. It denies framing when key entry is enabled. A malicious local application can forge HTTP headers, access the same OS session or replace credentials. Use only a trusted single-user workstation and keep the keyring locked when unattended. Environment overrides take precedence. Confirm the destination before reviewing compatible requests. A local model proxy can itself forward data.
