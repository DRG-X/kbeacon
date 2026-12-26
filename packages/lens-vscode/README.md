# KBeacon for VS Code

The extension uses the workspace-side `lens workspace scan` and `lens workspace graph` commands for source anchors. It reads the Lens server graph and finding API for live evidence. The extension does not require an external model or hosted service.

## Development

```sh
make setup
npm test --prefix packages/lens-vscode
ROSLENS_TEST_EXECUTABLE="$PWD/.venv/bin/lens" npm test --prefix packages/lens-vscode
```

The last command uses the actual repository CLI and ROS workspace fixtures. The extension build bundles the shared dashboard Copilot component and styles with the locked web dependencies. Launch a VS Code Extension Development Host with `code --extensionDevelopmentPath="$PWD/packages/lens-vscode"` and open a trusted ROS workspace. Set `roslens.lensExecutable` in user settings if the extension host cannot find `lens` on `PATH`.

## VSIX installation

From the checkout root, build the extension and package it for an authorized test environment.

```bash
npm run build --prefix packages/lens-vscode
revision=$(git rev-parse HEAD)
package_dir=$(mktemp -d)
(
  cd packages/lens-vscode
  npm_config_ignore_scripts=true npm exec --yes --package=@vscode/vsce@4.1.1 -- \
    vsce package --allow-missing-repository --no-dependencies \
    --baseContentUrl "https://github.com/DRG-X/roslens/blob/$revision/packages/lens-vscode/" \
    --baseImagesUrl "https://github.com/DRG-X/roslens/raw/$revision/packages/lens-vscode/" \
    --out "$package_dir/roslens.vsix"
)
code --install-extension "$package_dir/roslens.vsix"
```

Start `lens server` on the workspace host. The extension attaches to `http://127.0.0.1:7777` by default and displays waiting, unavailable, stale and connected observations separately. Use **KBeacon: Connect** to activate a remote HTTPS origin configured in user settings. Store optional server credentials with **KBeacon: Set Server Token**. KBeacon stores them in VS Code SecretStorage scoped to the server origin. The workspace extension runs alongside source files. The native fixture verifies installation and activation on both Remote-SSH and Dev Container workspace hosts.

Enable `roslens.autoStart` in user settings to start the configured Lens executable on an unused local HTTP loopback port. The extension uses VS Code storage for the local history database and configures the open workspace when one folder is open. An existing listener remains in service and is used for the normal connection attempt. The setting defaults to off.

## Evidence in the editor

- The Packages and Static Graph views link to local manifests and extracted call sites. Saving a source file invalidates the cached scan for its workspace folder.
- Live Graph and Findings show reported source data. **Run Doctor** requests a local diagnosis and displays the observed health score and findings.
- Bags lists recordings indexed by the connected server. Expand a recording to see topic types, message counts, measured rates and index issues. Index recordings from the dashboard after starting the server with `--bag-root`.
- CodeLens shows rates, endpoint counts and reliability where a call-site literal can be matched against a fresh graph. Literal launch names and remaps also work for publisher and subscriber call sites when the installed executable has a unique source and the observed node owns an endpoint of the same direction and type. Topic hovers display the associated types and findings for absolute literals. Dynamic or ambiguous launch bindings remain unresolved. Timer metrics remain unavailable in the current contract.
- **Find Publishers and Subscribers** lists static endpoint call sites for a selected absolute topic literal. Source inspection and Problems markers stay inside the open workspace. Live findings require corroborated source anchors before they enter Problems.
- **Explain Selection** matches selected editor text, or an explicitly entered terminal excerpt, to an observed rule ID or exact ROS entity. Matching terminal tokens also have a KBeacon link. The explanation uses evidence already received from the server and opens in the local KBeacon output channel.
- **Open Copilot** opens the dashboard's question and evidence component in a local editor panel. Ask when a current ROS observation is available. The workspace extension host sends the question in local-only mode to the connected server and scopes it to the observed source. The command requires no provider credentials or workspace notes.
- **New ROS 2 Node** and **Generate from Description** open a local scaffold diff and review digest. **Start Migration** opens the sourced report for Humble to Jazzy or Jazzy to Lyrical. All three use the workspace-side Lens executable and open untitled previews.

## Editor host verification

VS Code 1.149.0 ran in a sandboxed Linux Extension Development Host. The test granted workspace trust through the editor for a disposable fixture. KBeacon initialized after the grant and showed live CodeLens rates from 10.0 to 10.1 Hz for three Jazzy Fast DDS publishers.

The same editor host showed 1.0 Hz for a Python call to `create_publisher(..., '~/status', ...)` at `default_stream.py:18`. A literal XML launch renamed the node to `/lab/stream` and remapped the topic to `/lab/telemetry`. The test replayed a real Jazzy Fast DDS capture with fresh timestamps so the editor could exercise its live display. The Inspect command used `/lab/telemetry`. A CMake snapshot test also checked the equivalent YAML remap and rejected evidence owned by a different observed node. [Launch join fixtures](../../fixtures/ws_launch_graph/)

The Problems view located `DEP-004` at `broken_interfaces/CMakeLists.txt:5` and `DEP-006` at `broken_interfaces/CMakeLists.txt:6`. Each Quick Fix opened a diff for review. The editor's Apply and Undo controls changed the disposable manifest and restored its original SHA-256 `cd0c478588889c76beee41f47950c9ad13a1b532caeec6fbbc62fd0cdf2709a7`. [Dependency fixture](../../fixtures/ws_dep_checks/) · [Microsoft package signing keys](https://learn.microsoft.com/en-us/linux/packages#how-to-use-the-gpg-repository-signing-key)

The Bags view listed both six-second MCAP and SQLite fixtures from a local index. In the sandboxed editor, expanding the MCAP recording showed `/reading` as `sensor_fixture/msg/Reading` with four messages at 0.6 Hz. [Recording fixtures](../../fixtures/bags/)

In the sandboxed editor, explaining a selection containing `QOS-001` opened the KBeacon output channel. The editor's channel log contained the exact best-effort versus reliable mismatch, the observed topic and the local fix hint. Automated terminal link matching passed. Terminal link activation in the native UI remains pending.

The sandboxed editor opened a Python scaffold diff, a C++ prompt-generated diff and a Humble-to-Jazzy report with the exact tf2 header reference and release source. The disposable workspace had identical file paths and SHA-256 hashes before and after the three previews.

With auto-start enabled in a disposable editor profile, the extension started the real Lens executable and served the open workspace inventory. The owned loopback listener shut down when the editor closed. A separate test verified that an existing listener was left available.

The Copilot tests exercise the webview message boundary, local-only request, bearer-token scope, redirect rejection and minimal reply fields. The compiled extension client also received QOS-001 evidence from the real loopback Lens server seeded with a recorded Jazzy graph. The bundled editor form has a Chromium check under the restrictive webview CSP. Run it after `npm run build --prefix packages/web` with `npm run test:browser --prefix packages/web -- tests/copilot-editor.spec.mjs`.

The hosted smoke test at `1605c13` installed the packaged 16-file VSIX into a disposable native VS Code 1.149.0 profile. The test loaded the installed extension and verified the bundled script, stylesheet and license notices. Invoking Copilot again revealed the same panel. Use `[roslens editor package]` on `main` to repeat it. The hosted fixture at `bfa73a1` attached both native remote modes, approved the generated folders through Workspace Trust and installed the VSIX on each actual workspace host. Both hosts logged successful KBeacon activation after reloading. Run the `ci/editor-remote` fixture using `[roslens editor remotes]`, with the packaged feature smoke as its first step. [Remote hosts](https://github.com/DRG-X/roslens/actions/runs/49238223805/job/151478146741) Provider-filled generation and migration build verification are tracked in the acceptance ledger. [Installed native hosted test](https://github.com/DRG-X/roslens/actions/runs/49083625721)

Development dependencies are `@types/vscode` 1.95.0 and `@types/node` 20.19.43 (MIT), and TypeScript 5.9.3 (Apache-2.0). The extension uses the public VS Code SecretStorage, tree, code lens, reference, diagnostics and command interfaces. [Pinned VS Code API declaration](https://github.com/microsoft/vscode/blob/912bb683695358a54ae0c670461738984cbb5b95/src/vscode-dts/vscode.d.ts) · [VS Code source license](https://github.com/microsoft/vscode/blob/912bb683695358a54ae0c670461738984cbb5b95/LICENSE.txt)
