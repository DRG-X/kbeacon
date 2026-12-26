const assert = require("node:assert/strict");
const path = require("node:path");
const vscode = require("vscode");

async function run() {
  assert.equal(vscode.workspace.isTrusted, true);
  const extension = vscode.extensions.getExtension(
    process.env.ROSLENS_TEST_EXTENSION_ID ?? "roslens-private.roslens-vscode",
  );
  assert.ok(extension, "The extension development host did not load KBeacon");
  const installedRoot = process.env.ROSLENS_TEST_INSTALLED_EXTENSION_ROOT;
  if (installedRoot) {
    assert.equal(path.dirname(extension.extensionPath), installedRoot);
  }
  await extension.activate();
  for (const name of ["copilot.js", "copilot.css", "THIRD_PARTY_NOTICES.txt"]) {
    const asset = vscode.Uri.joinPath(extension.extensionUri, "dist", "copilot", name);
    assert.ok((await vscode.workspace.fs.stat(asset)).size > 0);
  }
  await vscode.commands.executeCommand("roslens.openCopilot");
  const panels = () =>
    vscode.window.tabGroups.all
      .flatMap((group) => group.tabs)
      .filter(
        (tab) =>
          tab.input instanceof vscode.TabInputWebview &&
          tab.label === "KBeacon Copilot",
      );
  for (let attempt = 0; attempt < 40 && panels().length === 0; attempt += 1)
    await new Promise((resolve) => setTimeout(resolve, 50));
  assert.equal(panels().length, 1);
  await vscode.commands.executeCommand("roslens.openCopilot");
  assert.equal(panels().length, 1, "Reopening Copilot should reveal its existing panel");
  await vscode.window.tabGroups.close(panels()[0]);
  console.log("Native VS Code loaded the Copilot assets and opened one webview panel.");
}

module.exports = { run };
