# ROS 2 diagnostic knowledge base

The local `errors/` catalogue includes reference entries for all M1 rules and source-backed entries for ROS 2, TF2, Nav2, Cyclone DDS and rosdep diagnostics. Each entry links to official documentation or the upstream code that emits the cited message.

Each YAML file contains a stable `id`, a `title`, `causes`, read-only `checks`, `fixes`, `related_rules` and source `links`. Machine-readable `category`, `distros` and optional `severity` accompany `patterns`, a list of regular expressions used by LOG-001. An empty `patterns` list makes an entry available for reference without configuring a log trigger. An empty `distros` list applies to independently versioned tooling. Exact distro-specific patterns cite reviewed source.

Review output and source before applying a fix. Some entries describe terminal diagnostics. LOG-001 matches them only if the observer actually receives the text in a log message.

## Offline search

Use `lens_kb_search` over MCP or send a JSON body such as
`{"query":"QOS-001 reliability","distro":"jazzy"}` to `POST /api/v1/kb/search`.
The in-process index uses the same packaged YAML entries as LOG-001. Exact rule
references restrict the results. A title match outranks a single match in the
body. An explicit distro includes matching entries and distribution-independent
tools. Omit it to search all entries.

Each page carries an evidence ID. When `truncated` is true, send the returned
`next_cursor` as `cursor` with the same arguments. Search does not load the linked
pages. Links document the subsystem or ROS behavior, while RosLens sets its own
thresholds. These 131 entries remain usable without downloaded documentation.

## Optional official ROS 2 documentation

Run `make kb-refresh` to download the pinned text for Humble, Jazzy, Kilted
and Lyrical. To install just one distribution, run
`uv run --locked python -m lens_server.documentation --distro jazzy`.
This is the only download step. It contacts raw.githubusercontent.com using
the [reviewed paths and SHA-256 hashes](../packages/lens-server/src/lens_server/doc_sources.json).
No API key or model is required. Query text and robot data stay local.

The cache lives in `$XDG_CACHE_HOME/roslens/docs` or
`~/.cache/roslens/docs`. Remove a distribution's JSON file to drop that
index. The builder checks source and index hashes and replaces each
distribution file atomically. A failed refresh leaves that distribution's
previous file in place. Missing or unverified indexes fall back to the
authored catalogue. A release with different pins requires a fresh index.

Use `{"query":"tf2 coordinate frames","distro":"jazzy"}` with the same KB
endpoint or MCP tool. Include a distro to search up to three matching
excerpts. The local index stores each chunk's terms as a sparse binary
vector. Search weights rare terms by inverse document frequency, uses
cosine ranking and boosts heading matches. The first curated result
retains priority. Exact rule IDs only return excerpts from pages already
linked by the matching guide. Each document hit has a `document` field
with its excerpt, official URL, attribution and stable identifier. Copilot
adds citations after validating the selected findings. Excerpts never
stand in for robot evidence and never enter provider requests.

Each distribution covers nodes, QoS, tf2, launch, lifecycle, composition,
tracing, release notes and C++ package migration. Excerpts are adapted from
the [ROS 2 Documentation contributors](https://github.com/ros2/ros2_documentation)
under [CC BY 4.0](https://creativecommons.org/licenses/by/4.0/).
Formatting, code blocks and tables may be omitted. Follow the cited page for
full context. Source review

Run `uv run --locked python tools/benchmarks/check_documentation.py` after a
refresh. It disables sockets during all 36 retrieval checks and four rule
citation checks. Append `--verify-urls` to separately check the rendered
pages online.
