# Third-party dependencies

No third-party source has been copied into the product. Dependencies are installed from their registries. Keep their notices with any future distributions, and review dependency and distribution scope when the locks change. KBeacon source is distributed under Apache-2.0. Third-party terms remain in force.

## Python

[uv.lock](../uv.lock) records versions and hashes for the full workspace across supported Python versions. The package manifests pin the direct runtime dependencies and the Hatchling build backend. Package metadata and license files are available from PyPI.

| Use | License | Packages |
| --- | --- | --- |
| Runtime | MIT | annotated-doc, annotated-types, anyio, FastAPI, Pydantic, pydantic-core, typing-inspection |
| Runtime | BSD-3-Clause | Click, idna, Starlette, Uvicorn, colorama |
| Runtime | MIT | exceptiongroup, h11 |
| Runtime | Apache-2.0 | opentelemetry-api |
| Runtime | PSF-2.0 | typing-extensions |
| Development | MIT | cfgv, filelock, identify, iniconfig, librt, mypy, mypy-extensions, platformdirs, pluggy, pre-commit, pytest, python-discovery, Ruff, tomli, virtualenv |
| Development | BSD-3-Clause | HTTPX, httpcore, nodeenv |
| Development | BSD-2-Clause | Pygments |
| Development | PSF license | distlib |
| Development | Apache-2.0 OR BSD-2-Clause | packaging |
| Build | MIT | Hatchling, trove-classifiers |
| Build and development | MPL-2.0 | pathspec |
| HTTPX HTTPS trust store | MPL-2.0 | certifi |

The MPL packages are installed as separate, unmodified dependencies. Product wheels do not bundle them. [PyPI package index](https://pypi.org/) · [Hatchling metadata](https://pypi.org/project/hatchling/1.33.0/)

| Use | License | Additional direct dependencies |
| --- | --- | --- |
| Server and MCP | MIT, BSD-3-Clause | PyYAML and MCP (MIT), websockets (BSD-3-Clause) |
| Workspace | MIT, BSD-3-Clause | tree-sitter, its grammars and PyYAML (MIT), Jinja2 and MarkupSafe (BSD-3-Clause) |
| Workspace file events | Apache-2.0 | watchdog 6.0.0, installed with the workspace-analysis package |
| Optional TUI | MIT, BSD-2-Clause | Textual, Rich, markdown-it-py, mdit-py-plugins, linkify-it-py and mdurl (MIT), and Pygments (BSD-2-Clause) |
| ROS bag analysis | MIT, Apache-2.0, zlib and BSD-family | MCAP and DuckDB (MIT), Rosbags (Apache-2.0), APSW (zlib), NumPy and its bundled notices (BSD-family and permissive components) |
| Bag fixtures | MIT | mcap-ros2-support |

The runtime locks Python MCP to 1.30.0. The reviewed PyPI advisory query found eight matches on 1.26.0 and zero across the 71 locked runtime package versions after the update on 13 December 2026. [MCP release](https://pypi.org/project/mcp/1.30.0/) · [GitHub Advisory Database](https://github.com/advisories?query=ecosystem%3Apip+mcp)

The same review covered 90 Python package versions with development dependencies enabled after updating pytest to 9.0.3. The pre-commit dependency group entry requires Python 3.11 or newer because the patched filelock releases require it. The documented development setup uses Python 3.12, and packaged ROS use continues to support the Humble Python 3.10 interpreter. The full npm audits for the dashboard and editor each returned zero advisories after the dashboard lock moved to cross-spawn 7.1.2 and minimatch 11.0.13. [pytest advisory](https://github.com/advisories/GHSA-6w46-j5rx-g56g) · [filelock release](https://pypi.org/project/filelock/4.3.2/) · [Dashboard lock](../packages/web/package-lock.json)

## JavaScript and TypeScript

The [npm lockfile](../packages/web/package-lock.json) records every exact version, integrity value and license declared by the registry. The runtime client uses openapi-fetch and openapi-typescript-helpers (MIT). openapi-typescript (MIT) and TypeScript (Apache-2.0) regenerate and check the generated client. ESLint, typescript-eslint and Prettier (MIT) are development tools. The resolved development tree also uses ISC, BSD-2-Clause, BSD-3-Clause, BlueOak-1.0.0, Python-2.0 and dual MIT/CC0-1.0 licenses. Install JavaScript tooling with lifecycle scripts disabled. [OpenAPI TS](https://github.com/openapi-ts/openapi-typescript) · [TypeScript](https://github.com/microsoft/TypeScript)

The VS Code extension uses the MIT editor type declarations. Its bundled Copilot webview includes React, React DOM, Scheduler, TanStack React Query and Query Core under the MIT license. The extension package includes their notices in `dist/copilot/THIRD_PARTY_NOTICES.txt`. The standalone MCP Inspector used for local verification identifies its code as MIT and Apache-2.0 during its documented licensing transition. [Inspector license](https://github.com/modelcontextprotocol/inspector/blob/main/LICENSE)

The dashboard uses React, React Flow, TanStack Query and Virtual, Dagre and Vite (MIT), with Lucide (ISC). Playwright is used for local QA (Apache-2.0). The packaged fonts retain their SIL Open Font License 1.1 notices. [Notices](../packages/web/public/licenses)

## ROS and CI

| Dependency | License and use |
| --- | --- |
| ROS official images, Humble, Jazzy and Lyrical | Pinned manifests, with package licenses as published by their projects and distribution maintainers. Build and integration bases. [Image provenance](IMAGE_NOTICES.md) |
| rclpy, demo_nodes_cpp, rmw_cyclonedds_cpp | Apache-2.0. ROS bindings, healthy fixture processes and the second tier-1 RMW for integration. [rclpy](https://github.com/ros2/rclpy) · [Demos](https://github.com/ros2/demos) · [Cyclone DDS RMW](https://github.com/ros2/rmw_cyclonedds) |
| std_msgs and tf2_msgs | Apache-2.0 and BSD-3-Clause, respectively. Message definitions used by the fixture and recorder. [std_msgs](https://github.com/ros2/common_interfaces/tree/rolling/std_msgs) · [tf2_msgs](https://github.com/ros2/geometry2/tree/rolling/tf2_msgs) |
| Nav2 and twist_mux | Apache-2.0. ROS Jazzy packages used in the isolated simulation image. The opt-in velocity fixture uses the installed multiplexer and checks every route through the existing Collision Monitor. [Nav2 license](https://github.com/ros-navigation/navigation2/blob/1.3.14/LICENSE) · [twist_mux license and source](https://github.com/ros-teleop/twist_mux/tree/4.5.0) |
| actions/checkout, actions/setup-node, astral-sh/setup-uv | MIT. Used at pinned commits in the workflow. [Workflow](../.github/workflows/quickstart-smoke.yml) |
| uv | Apache-2.0 OR MIT. Workspace and lock tooling. [uv](https://github.com/astral-sh/uv) |
| Babeltrace 2 and LTTng | Optional distro-supplied CTF reader and integration-fixture recorder. Babeltrace uses MIT with component-specific notices. The product imports the system Babeltrace Python binding and does not bundle it. [Babeltrace license and notices](https://github.com/efficios/babeltrace/blob/v2.0.5/LICENSE) · [Trace setup](../packages/lens-ci/README.md#linux-userspace-trace-import) |
| Chromium and util-linux | System executables for optional Linux PDF export. Chromium uses BSD-3-Clause with component-specific notices. The installed util-linux package carries its component licenses. The product invokes the installed executables without bundling them. [Chromium license](https://chromium.googlesource.com/chromium/src/+/main/LICENSE) · [util-linux licenses](https://github.com/util-linux/util-linux/tree/master/Documentation/licenses) · [PDF export](BAG_PDF.md) |

Security checks use [Gitleaks 8.30.1](https://github.com/gitleaks/gitleaks/tree/v8.30.1) (MIT) and [TruffleHog 3.100.2](https://github.com/trufflesecurity/trufflehog/tree/v3.100.2) (AGPL-3.0) as separate command-line scanners. Neither ships with the product. GitHub CodeQL analysis runs in CI under the service terms.

## Launch inventory check

The installed Python 3.12 candidate included 58 locked third-party runtime distributions for the selected environment. All supplied license metadata or license text. The bundled APSW license resolves the generic metadata label. The Jinja2 and lz4 metadata references were checked against their installed BSD license files. The 35 dashboard production components declare BSD-3-Clause, ISC, MIT or OFL-1.1. Review platform-specific wheel contents, system image libraries and vendor extension assets at final distribution review. [candidate](RELEASE_CANDIDATE.md)

The official pinned Jazzy Ubuntu 24.04 image's package database lists 599 installed packages on amd64, including architecture-independent packages. The read-only inventory found local copyright files for 574 package names. The remaining set includes colcon Python packages whose local copyright files were absent. The image includes reciprocal-license components such as Bash, Coreutils, GNU grep and Readline. Review the notices and corresponding-source obligations for the image before distribution. [Image inventory generator](../tools/release/os_sbom.py) · [Pinned Dockerfile](../docker/release.Dockerfile)

## User-requested documentation cache

The [ROS 2 documentation](https://github.com/ros2/ros2_documentation)
is by ROS 2 Documentation contributors under
[Creative Commons Attribution 4.0 International](https://creativecommons.org/licenses/by/4.0/).
The wheel carries path and digest metadata. The optional refresh creates
local plain-text excerpts with formatting adapted and code and tables omitted.
Each excerpt includes attribution, license URL and its original page URL.
Keep those notices if sharing adapted excerpts. The license applies to the
upstream documentation. KBeacon source licensing is unchanged.

## Documentation build

[MkDocs Material 9.6.22](https://github.com/squidfunk/mkdocs-material/tree/9.6.22) and MkDocs use the MIT license. The docs build uses bundled search and system fonts.
