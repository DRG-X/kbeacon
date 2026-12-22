# Privacy and security

The diagnostics server binds to loopback by default. RosLens uses local SQLite storage for graph snapshots, diagnostic state, and observed log records. Graph names, timestamps, parameters, and log messages can contain environment details. Review a capture before sharing it outside the machine.

The agent uses DDS observations and the supported read-only ROS services. Resource measurements and parameters are included when the agent can establish the relevant source. Credential-like parameter names have their values redacted. Heavy message types begin in on-demand mode, and the agent limits received samples.

The Overview diagnostics hierarchy retains recent component names, status messages and a bounded set of reported values in local snapshots. It omits diagnostic hardware IDs and redacts values whose keys look like credentials. Free-text names and messages can carry identifying details. Review either before sharing a snapshot.

Remote agent ingestion requires a configured bearer token. Use an HTTPS origin or a loopback endpoint through an SSH tunnel. A remote server bind requires separate agent and access tokens. Monitoring changes from the local dashboard require a matching browser origin.

Offline diagnosis and deterministic explanations work without an external model. When using a separate MCP client, review that client's provider, transfer, and retention settings.

## Optional documentation downloads

Running `make kb-refresh` requests fixed public ROS 2 source pages from
raw.githubusercontent.com. The host sees standard connection metadata
and the selected files. No workspace, robot observations, questions or
provider credentials are sent. The [index](../kb/README.md#optional-official-ros-2-documentation)
stays in the user's cache. Searching reads local files only. Choosing a
citation opens the external site in the browser.

## Optional local diagnostics

The first-run wizard and Settings offer two independent choices. Both are off initially. Enabling a choice stores only the related counters in browser storage on the dashboard origin.

| Choice | Events |
| --- | --- |
| Usage counts | Check source and Run Doctor actions |
| Crash counts | Browser error and unhandled rejection classes |

The counters contain no event timestamps, source identifiers, ROS names, messages, code, file paths, URLs or stack traces. They stay in the browser. Use **Clear local counts** or turn a choice off in Settings to remove the recorded counts. The dashboard also stores the theme and whether first-run setup was completed.

The opt-in Anthropic path for CLI and loopback dashboard questions presents each exact request body in the server terminal before transfer. The process reads the key from its environment or the opt-in OS keyring and writes approved request bodies and usage to the specified private audit file. The CLI and dashboard share a private, per-user daily ledger of spend and reservations. Read the provider's retention terms before enabling it. [Reviewed provider commands](QUICKSTART.md#reviewed-anthropic-questions)

The reviewed provider accepts finding-scoped `get_topic_stats` and `get_qos_report` requests. Context is bounded to three windows and eight endpoint pairs. Raw identities, headers and samples stay local. Ambiguous, absent or cross-source data cannot establish a diagnosis. The reviewed health tool exposes numeric overall and category scores and temporary candidate references. Guide lookup takes a temporary finding reference and returns only diagnostic vocabulary and counts of causes, checks and fixes. Official document excerpts and URLs stay local. Declining an unsent request releases its reservations. Incomplete usage after sending keeps the conservative reservation and stops the run.

Runtime Explain can reuse a local index of up to 256 selections in `$XDG_STATE_HOME/roslens/provider-explanations.sqlite3`, using `~/.local/state` when `XDG_STATE_HOME` is unset. The file is private to the current OS user and stores hashed fingerprints and temporary evidence aliases. Set `cache_explanations` to `false` in the Anthropic configuration to disable this storage.

Use `lens support-bundle` for a redacted local archive of software versions and, if selected, aggregate observation and finding counts. Review an archive before manually sharing it. [Support archive](QUICKSTART.md#support-archive)

A reviewed `get_tf_tree` request uses a temporary finding reference. RosLens
returns up to eight linked frames and ancestors, with per-result integer
identifiers, parent links, rates, ages, static flags and conflict counts.
This can disclose part of the robot's topology. Frame names, positions,
orientations, log text and timestamps stay local. The next request includes
the actual tool result for review. A transform read alone cannot support
a diagnosis without the associated finding evidence.

## Demo and update checks

The demo uses bundled captures on loopback. It needs no provider credentials. The update check runs only when you request `roslens update --check`. It requests public version metadata from `https://pypi.org/pypi/roslens/json`. PyPI can see ordinary connection metadata such as your IP address. The request excludes ROS data, local files and usage counters. The installer contacts package registries when fetching dependencies.

## Optional credentials and compatible endpoints

When enabled, [local key entry](KEYS.md) sends the secret through the local browser connection to the server for storage in your OS keyring. Saving a key does not initiate an external request. Remove the stored value through Settings, or remove the matching RosLens entry in the OS credential manager. The experimental Chat Completions path can send approved request bodies to OpenAI, OpenRouter or a local process. The selected endpoint may log, retain or forward this information. Review its destination and retention policy before use. Keep audit files private.
