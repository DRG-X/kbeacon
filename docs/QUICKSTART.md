# KBeacon quickstart

## Install the Linux archive

Use Ubuntu 24.04 on x86-64 or ARM64, Python 3.12 with `venv` support and a current browser. On Ubuntu, the `python3.12-venv` OS package provides the tools for creating the isolated environment. The demo has no ROS, account, robot or provider credential requirement. Live Jazzy diagnostics need a correctly sourced ROS 2 environment and compatible system Python.

Download the KBeacon archive and its matching Cosign verification bundle from the approved versioned release. Use the exact workflow identity and issuer printed on the Kinatrel install page. Verify before extracting or executing anything. From the extracted folder run:

```sh
sh install.sh
~/.local/share/kbeacon/venv-0.1.0/bin/roslens demo
```

The installer uses the bundled Python wheels offline. Specify a new directory as the first argument to choose another location. Set `ROSLENS_PYTHON` to an absolute Python 3.12 executable to override the default. Existing directories are preserved. Installing a new version creates a separate environment by default.

For the commands below, activate the installed environment with `source ~/.local/share/kbeacon/venv-0.1.0/bin/activate` or use the absolute CLI path. To uninstall, stop the running processes, deactivate the environment, then remove the installation directory. Local observations, bag indexes, workspace files and OS keyring entries have separate lifetimes. [Data handling](PRIVACY.md)

## Try the recorded mismatch

From an installed wheel, run `roslens demo`. The default address is `http://127.0.0.1:7777/?demo=1`. Follow the finding, graph and evidence steps. Compare the healthy source with the mismatch. Stop the server with Ctrl+C.

Run `roslens setup` for interpreter, ROS, dashboard and port checks. In a sourced ROS environment, run `roslens up --open`. A demo is recorded data, never proof of a live connection. To remove a pipx installation run `pipx uninstall roslens`.

For live ROS on Windows use a supported Ubuntu environment in WSL2. On macOS use Linux in a container or on a remote host and forward loopback over SSH. Discovery across container networks depends on DDS configuration.

## Run the checkout

Use Python 3.12, uv, Node.js 24, and Make. The offline fixture uses a captured ROS 2 graph. It runs without a ROS install or AI credentials.

The optional pre-commit development hooks use Python 3.11 or newer. The Python requirement comes from the patched filelock dependency. [Dependency inventory](THIRD_PARTY.md)

```sh
make setup
make test
npm run build --prefix packages/web
uv run --locked roslens doctor --snapshot fixtures/snapshots/jazzy-fastrtps-healthy.json
uv run --locked roslens doctor --snapshot fixtures/snapshots/jazzy-fastrtps-qos_001.json --format sarif
uv run --locked roslens server --snapshot fixtures/snapshots/jazzy-fastrtps-qos_001.json --open
```

The healthy replay exits 0. The mismatch exits 1 at the default error threshold. The browser connects to `127.0.0.1:7777`. The bundled report shows the observed profiles behind QOS-001.

In the Findings inspector, use **Acknowledge** after reviewing an active finding. Use **Clear acknowledgement** to return it to the open state. Continued observations can resolve either state when the condition clears. Load an explicit `--ignore-file` for temporary suppressions with a recorded reason and expiry. [Finding suppressions](FINDING_SUPPRESSIONS.md)

## Wheels and live ROS

Build the dashboard before producing the CLI wheel. For an offline install from a checkout, build the seven workspace wheels from the complete checkout and stage the hash-locked runtime wheels as described in the [release candidate guide](RELEASE_CANDIDATE.md).

The CLI wheel embeds the dashboard and agent module. For live use, source ROS 2 and run `roslens setup` to diagnose interpreter compatibility. `bash packages/lens-cli/tests/verify-pipx.sh` stages an offline wheelhouse and checks a clean install, the live dashboard startup and an OpenSSH TUI session. In the checkout, source the colcon overlay with `lens_agent`, then use `uv run --locked roslens up --open`. [Agent setup and tests](../packages/lens-agent/README.md)

Open **Overview → ROS diagnostics** to browse recent component statuses from `/diagnostics` and `/diagnostics_agg`. Expand a component to see its message, observation time and reported values. Component statuses expire 30 seconds after the last update. [Snapshot data handling](PRIVACY.md)

The graphical install check used a fresh Ubuntu 24.04/Jazzy container with networking disabled. It installed `roslens` with pipx and `/usr/bin/python3` from a local wheelhouse. The installed CLI dispatched its loopback URL to sandboxed Chromium through the test harness. The renderer ran on the test host and reached the isolated dashboard through a Unix socket forwarding loopback traffic. It confirmed both live nodes in the API and rendered `/talker` and `/listener` in the graph 5.801 s after starting `lens up --open`. Chromium made zero external requests. M1.1 evidence

Stop the running `lens up` or `lens server` session with Ctrl+C before uninstalling a pipx installation.

```sh
pipx uninstall roslens
```

Manage the recording database and other workspace data separately. With `lens up`, the database location is the path supplied to `--database`, or `.lens/observations.sqlite3` in the working directory by default. [Local data handling](PRIVACY.md)

## Offline tools

```sh
uv run --locked roslens workspace graph fixtures/ws_faults
uv run --locked roslens workspace diagnose fixtures/ws_dep_checks
uv run --locked roslens doctor --workspace fixtures/ws_dep_checks --format sarif
uv run --locked roslens workspace diagnose fixtures/ws_api_deprecation --from humble --to jazzy
uv run --locked roslens workspace conventions fixtures/ws_faults
uv run --locked roslens tui --snapshot fixtures/snapshots/jazzy-fastrtps-qos_001.json
uv run --locked python fixtures/bags/generate.py artifacts/sample-bags
uv run --locked roslens bag summary artifacts/sample-bags/sample.mcap
uv run --locked roslens doctor --bag artifacts/sample-bags/sample.mcap --fail-on warning
uv run --locked roslens ask 'How many messages were recorded on /reading?' --bag artifacts/sample-bags/sample.mcap --json
uv run --locked roslens bag report artifacts/sample-bags/sample.mcap --format html
uv run --locked roslens ci --help
uv run --locked roslens migrate fixtures/ws_faults --from humble --to jazzy
uv run --locked roslens scaffold node_py example_node --workspace /path/to/workspace
uv run --locked roslens generate 'Create a Python node called status_probe in /lab with a 250 ms heartbeat period.' --workspace /path/to/workspace
uv run --locked roslens scaffold launch_test example_node --workspace /path/to/workspace
uv run --locked roslens scaffold devcontainer example_project --distro jazzy --workspace /path/to/workspace
```

For the Bags dashboard, start `lens server --bag-root /path/to/recordings` and enter a path relative to that directory. Indexing runs locally and can be cancelled.

Doctor accepts a workspace path or an MCAP or SQLite recording for offline diagnosis. Both modes support text, JSON, SARIF, Markdown and HTML reports. Workspace SARIF includes relative source locations. Set `--fail-on` to the minimum severity that should return exit code 1, or use `--fail-on never` for a report without a severity gate. Recordings use the local index cache. Override its location with `--bag-cache PATH`.

To export a numeric slice, enter a `/topic:field` selector, choose CSV or Parquet, and enter an optional nanosecond range. The start is inclusive and the end is exclusive. Empty time inputs use the selected evidence window or the recording bounds. Browser exports support one field and up to 100,000 rows. For multiple fields or larger exports, use `lens bag slice RECORDING slice.parquet --fields /topic:field /topic:other_field`. Both formats retain the integer `timestamp_ns` column. In PlotJuggler 4.2.1, open the CSV and select `timestamp_ns` as the time column. Use the exported integer timestamp for exact nanosecond comparisons. [PlotJuggler CSV import](https://plotjuggler.com/plotjuggler-csv-import/)

Pass an explicit migration pair to include informational API findings in workspace diagnostics. wheel installations need the `migrate` extra. [Catalogue-backed diagnostics](rules/DEP-012.md)

For a migration with supported deterministic edits, run `lens migrate PATH --from humble --to jazzy --prepare` and review the diff and digest. Run the same command with `--apply --approve DIGEST` from a clean Git workspace root to create a migration branch, apply the reviewed changes and write `MIGRATION_REPORT.md`. The receipt includes the branch name and the undo token for `lens patch undo PATH TOKEN`. The target build remains a separate verification step.

Use `lens migrate PATH --from humble --to jazzy --build-log FILE` to include observations from one saved colcon invocation in a migration report. Add `--json` to get the package outcomes, diagnostics and any recorded summary as structured data. The supplied log does not establish a target distro or revision.

Use `lens workspace diagnose PATH --rosdep-distro jazzy` to check unresolved dependencies with the installed rosdep and its cached Ubuntu rules. [Local rosdep diagnostics](rules/DEP-005.md)

Use `lens workspace build-log PATH --log FILE` to read package outcomes and source locations from a saved colcon console transcript. [Colcon fixture](../fixtures/ws_build_log/)

Start `lens server --workspace-root PATH --workspace-write` to enable scaffold Apply and Undo in the loopback dashboard. In Workspace, preview the scaffold and review the diff before applying. If you set `--generation-distro jazzy`, complete the sandbox checks before applying a full package. Standalone templates and previews generated without a verifier display an unverified Apply button. A review expires after ten minutes or when the server restarts. The dashboard shows a recovery token after each apply. Save it to run `lens patch undo PATH TOKEN` after closing the dashboard.

An embedded server can inject a zero-cost `ScaffoldProvider` into `WorkspaceService`. The loopback dashboard adds an unchecked provider option to the prompt form. The adapter receives the submitted prompt and, after an invalid proposal or failed static check, a single correction code. The supported proposal contains template options and optional heartbeat text. The exact rendered files pass local dependency, concurrency and syntax checks before review. The packaged CLI uses the deterministic parser. [Provider contract](../packages/lens-workspace/src/lens_workspace/scaffold_provider.py)

With sandbox verification enabled, the provider can make two corrections after a failed build or smoke test. It receives the names of the completed checks, while the log stays in the dashboard. Apply is available after the final draft passes, with a maximum of three sandbox attempts.

In the dashboard Workspace view, **Check source diagnostics** runs the dependency and callback analysis on the configured workspace. The table shows the rule, severity, and relative file location. Use `lens workspace diagnose PATH` for the complete machine-readable result.

Select **Preview fix** on a supported DEP-004 or DEP-006 row in the loopback dashboard to review the exact manifest change and digest. Applying a reviewed change uses the CLI or VS Code workflow.

Select **Compare with observed graph** to see how the current ROS node names, launch declarations or endpoints match source declarations. In the loopback dashboard, select a file location to open a read-only excerpt from the current workspace index. Keep the dashboard on the same origin as the local server to use source excerpts. Workspace evidence

Save local robot context in `.lens/notes.md` under the directory passed to `lens server --workspace-root`. In the loopback Copilot dialog, select **Include workspace notes** to attach the file to the local response alongside observed findings. The file must be regular UTF-8 text and at most 8 KiB. The notes stay on the machine serving the dashboard.

Open **Launch files** in the Workspace view or run `lens workspace launch-graph PATH` to inspect supported Python, XML and YAML launch nodes, remaps and inline parameter declarations. Both views include exact source locations and flag unresolved actions. [Launch graph fixtures](../fixtures/ws_launch_graph/)

Add `--rule-file .lens/rules/scan-rate.yaml` to a local Doctor run or server startup to evaluate a custom measurement threshold. [Custom rules](CUSTOM_RULES.md)

`lens doctor --live --window 10s` samples the sourced ROS graph with the same observer used by `lens up`. One-shot findings can use observed topic rates, logs, parameters and transforms without a server. [100-topic timing fixture](../fixtures/doctor_scale/)

In the topic inspector, **QoS Advisor** recommends a profile from the observed topic name and message type. Select a role to override its inference. With a configured local workspace, **Preview QoS fix** shows a one-token change for a supported Python or C++ subscription that rejects a best-effort publisher. Review delivery requirements before applying it. The CLI accepts a saved graph for both operations.

```sh
lens qos /lab/state --snapshot capture.json --role latched
lens qos /lab/state --snapshot capture.json --workspace . --subscriber /lab/reader
```

After reviewing the proposed change, repeat the same CLI command with `--approve DIGEST` using its displayed digest. The command returns a token for `lens patch undo WORKSPACE TOKEN`.

To benchmark an uncached 10 GB synthetic recording, run `uv run --locked python tools/benchmarks/bag_index.py --scratch /path/with/free/space` on the reference laptop. It generates and removes the temporary recording and index and reports byte count, elapsed time and peak CLI RSS.

Install the optional `tui` extra with the CLI wheel to use the terminal interface outside this checkout. Keys `1` through `7` switch views, `/` filters the current evidence, and `q` exits. With a running loopback server, `lens tui` polls the current observation. Set `NO_COLOR=1` for monochrome terminals.

Scaffolds preview a diff and review digest. Use `--approve` with that exact digest to write the files and receive an undo token. `lens patch undo WORKSPACE TOKEN` restores the verified previous bytes.

`lens generate` accepts a single supported scaffold request and runs entirely offline. In the Workspaces dashboard, choose **Describe scaffold** to preview the same request. Use a literal package name and request a supported template. [Examples and evaluation](../fixtures/eval_generation/)

Service and action scaffolds use the workspace language when source files and build declarations agree. Choose Python or C++ explicitly to override that default. Python is used when evidence is mixed or incomplete. The preview shows the observed conventions. `lens workspace conventions` provides their source paths, including supported filename styles and matching `SPDX-License-Identifier` tags from leading comments. The license field describes existing workspace sources. [SPDX header format](https://github.com/spdx/spdx-spec/blob/aadf3b0b8dbbabdb4d880b0fc714255fea436ff7/chapters/using-SPDX-short-identifiers-in-source-files.md)

Consistent source filenames can set the generated Python module or C++ implementation filename. The ROS node, executable, launch file and parameter file use the requested ROS identifier. Mixed filename evidence preserves the default source filename. [Convention tests](../packages/lens-workspace/tests/test_conventions.py)

Scaffolds that generate tests adopt `tests/` when it is the only observed test layout. Mixed or incomplete evidence retains `test/`. The generated pytest configuration and CMake test commands use the selected directory. Verification

Scaffolds with a period parameter use the workspace's consistent key style when the code graph resolves at least two distinct names in that style. The generated declaration, YAML and tests use the same `period_ms`, `periodMs` or `PeriodMs` key. The `--period-ms` option sets the value in milliseconds. Workspace convention evidence

The generated heartbeat publisher uses the observed keep-last queue depth when `std_msgs/msg/String` publishers on two or more topics agree and the source analysis sees only a depth setting. Mixed or incomplete evidence retains depth 10. Publisher convention evidence

The Workspace screen refreshes its inventory and code graph after saved source changes. The server groups changes after 300 ms of quiet and the open screen checks once a second. Use **Rescan workspace** for an immediate refresh. [Workspace analysis](../packages/lens-workspace/README.md)

Add `--verify jazzy` to `lens generate` to lint, compile, test and launch the generated package in an existing `roslens-m0-jazzy:test` image over a local Docker Unix socket. Use `--generation-distro jazzy --workspace-root /path/to/workspace` with `lens server` to enable the same check in the loopback dashboard. Both accept `humble`, `jazzy` and `lyrical` with the corresponding image already installed. The verifier stages only generated package files, disables network access and image pulls, and reports results beside the review digest. Doctor checks the graph and endpoint policies observed at the end of the ten-second launch. [Image setup](CI.md) · [Launch tests](../fixtures/scaffold_launch_tests/) · [Infrastructure templates](../fixtures/scaffold_infrastructure/)

In a trusted VS Code workspace, DEP-004 and supported DEP-006 Problems offer a manifest diff for review. Applying requires a separate action and saved source buffers. The extension returns an undo token after the reviewed change.

## MCP

Start the local KBeacon server first. The MCP server exposes read-only tools for the observed graph, diagnosis, topic statistics, endpoint policies, transform lookup, logs and parameters. With a configured bag root and an indexed recording, it can list recordings, query evidence-backed metrics and read bag anomalies. Use the full path to `lens` if the MCP client starts outside the activated environment.

Start `lens server --workspace-root PATH` to use `lens_search_code_graph` and `lens_graph_diff`. Search accepts an exact resolved entity name, an optional entity kind and a limit. Graph diff uses the selected observation and includes the available source locations and match methods. `lens ask --bag PATH` runs local recording questions without starting a server. Use `--json` for the cited measurement and time bounds.

Use `lens_kb_search` to find local guidance by rule ID or keywords. An optional `distro` limits matches, for example `{"query":"QOS-001 reliability","distro":"jazzy"}`. In **Findings**, choose **Explain** for the matching guide’s checks and source links. KBeacon contacts no external documentation service during search.

Use `lens_run_rule` with `{"rule_id":"QOS-001"}` to evaluate one snapshot rule on the selected source. It uses active rate settings, custom rules, recent logs and suppressions without changing acknowledgement or occurrence counts. Both new tools return pages of at most 8 KiB with evidence IDs. Pass `next_cursor` as `cursor` on the same query. Restart at page one if the selected graph changed and the cursor is invalid. An unknown rule returns `unknown_rule`. An empty result with no error means the selected evaluator produced no findings.

Add `--workspace-root PATH` to the stdio `lens mcp` command to enable `lens_propose_patch` for DEP-004 and DEP-006. Pass the current diagnostic code and exact file, line and column. The tool returns the manifest diff and review digest. The same preview is available to the same-origin loopback API. Apply and undo use the existing approved workspace patch workflow.

For Claude Code, register the local stdio server with the following command.

```sh
claude mcp add --transport stdio roslens -- lens mcp
```

For Cursor, add the same command to its MCP configuration.

```json
{
  "mcpServers": {
    "roslens": {
      "command": "lens",
      "args": ["mcp"]
    }
  }
}
```

Review which observations a connected client may transmit before granting it access. [Privacy and security](PRIVACY.md)

### Reviewed Anthropic questions

The local question command defaults to deterministic evidence. The optional Anthropic route uses a local JSON configuration and requires a terminal to approve each exact request body. The provider receives a closed vocabulary and temporary evidence references. The local renderer resolves them back to verified facts. Store the authorized key in `ANTHROPIC_API_KEY` through your local secret manager.

The model can request `get_findings`, `get_evidence`, `get_health`,
`kb_search`, `get_topic_stats`, `get_qos_report` and `get_tf_tree`. The last four use a
candidate alias. A topic read requires one unambiguous topic in the same
snapshot. It returns up to three windows or eight policy comparisons.
A TF read follows up to eight finding-linked frames and their ancestors.
The numbers that identify frames apply only within that result. A parent
link can exist without its own record. Larger results are marked as truncated. The model can inspect
diagnostic terms and guide counts, while the client resolves the source
locally. Health, topic data and guidance are context. A diagnosis still requires
evidence returned for that finding.

With an approved spend cap in micro-USD, use a new audit path.

```sh
lens ask 'Explain QOS-001' --json \
  --anthropic-config ./approved-models.json \
  --provider-cap-microusd "$APPROVED_CAP_MICROUSD" \
  --provider-audit ./local-copilot-audit.jsonl
```

The JSON reply reports provider calls, token counts, estimated cost for reported usage, and the number of calls for which the provider returned no usage. A response that fails tool validation can still contribute reported cost. The locally owned audit file records each approved payload and outcome. [Model configuration and evaluation](../fixtures/eval_copilot/)

A repeated Explain request can reuse a validated runtime evidence selection from the local cache. A cache hit reports `cached_explanation: true` and zero provider calls or spend. A different model, ROS distribution, finding, or projected evidence requires a fresh selection. Code-linked findings and requests using workspace notes skip this cache. Set `cache_explanations` to `false` to disable local reuse and `cache_prompt` to `false` to omit Anthropic prompt cache markers.

Use `lens ask --mode investigate` for a reviewed plan with up to 12 read-only tool calls. Configure the optional `investigate` model route for a separate model. Ctrl+C stops the terminal run.

The same configuration, cap and audit options work with `lens ci compare BASELINE CURRENT`. The model ranks numeric and categorical facts. The local report renders the selected evidence and computes its original regression exit status.

The dashboard can use the same reviewed provider and daily ledger in a local terminal session. Set `daily_cap_microusd` in the model configuration and start with a new audit path.

```sh
lens up --open \
  --anthropic-config ./approved-models.json \
  --provider-cap-microusd "$APPROVED_CAP_MICROUSD" \
  --provider-audit ./local-dashboard-audit.jsonl
```

In **Copilot**, select **Investigate** to preview the plan, then **Start investigation**. The local path ranks relevant findings in the selected snapshot and reads up to 12 evidence pages. The results show each read, ranked causes and any gaps. Use **Stop investigation** or close the dialog to cancel. A disconnected dashboard stops unconfirmed requests and subsequent provider turns. A request already sent can still finish and incur charges.

Answers remain local until you select **Use Anthropic with terminal review**. Each proposed request shows its exact body and a one-time approval code in the server terminal. The approval expires after 60 seconds. The dashboard shows the current session estimate, shared daily budget usage and the provider's reported cost for each answer. If the estimated run exceeds the remaining cap, KBeacon returns its local answer before sending a request.

### Support archive

Generate a local archive of software versions and platform details.

```sh
lens support-bundle --output ./roslens-support.tar.gz
```

Add `--snapshot CAPTURE.json` to include aggregate node, topic and finding counts. The archive contains a JSON manifest and a short README. Review it before sharing. [Threat model](THREAT_MODEL.md)

### Dashboard first-run setup

Open **First-run setup** from an empty graph or from Settings. Choose a live ROS graph, a saved recording or a workspace to see the corresponding launcher command. For a live source, **Check source** reports whether the server sees ROS nodes.

Usage and crash counts are independently opt-in. Settings displays and clears the saved counts. [Privacy](PRIVACY.md#optional-local-diagnostics)

The reviewed options also work with `lens workspace fix PATH`, `lens generate PROMPT`, `lens bag ask RECORDING QUESTION` and `lens migrate PATH --from FROM --to TO`. All use a new audit file and an approved per-run cap.

- Workspace Fix ranks known manifest repairs. The returned diagnostic includes the precise location to use with the existing review digest.
- Generate uses typed template options and requires a locally installed verification image selected by `--verify`. Use `--provider-plan FILE` to save the exact verified patch plan and `lens patch apply WORKSPACE FILE --approve DIGEST` after reviewing it.
- A supported recording question works locally. The reviewed route can interpret additional paraphrases that name one observed signal. The local bag reader supplies the answer and times.
- Migration ranks the existing source-backed residual evidence. Source files and saved build log text stay local.

Set `daily_cap_microusd` in the provider JSON to apply an additional budget across CLI runs. The local ledger reserves each turn before it is sent and returns unused capacity when reported usage arrives. A request with an uncertain outcome retains its reservation for the current UTC day.
