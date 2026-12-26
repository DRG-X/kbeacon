import * as vscode from "vscode";
import { previewGeneration, previewMigration } from "./data.js";

export function registerAuthoring(
  subscriptions: vscode.Disposable[],
  executable: () => string,
): void {
  async function folder(): Promise<vscode.WorkspaceFolder | undefined> {
    if (!vscode.workspace.isTrusted) return;
    const active = vscode.window.activeTextEditor?.document.uri;
    const focused = active && vscode.workspace.getWorkspaceFolder(active);
    const folders = vscode.workspace.workspaceFolders ?? [];
    const selected =
      focused ??
      (folders.length === 1
        ? folders[0]
        : await vscode.window.showWorkspaceFolderPick({
            placeHolder: "Select a ROS workspace",
          }));
    if (selected && ["file", "vscode-remote"].includes(selected.uri.scheme))
      return selected;
    void vscode.window.showInformationMessage(
      "Open a local ROS workspace to preview changes.",
    );
  }

  async function openPreview(
    selected: vscode.WorkspaceFolder,
    language: "diff" | "markdown",
    prepare: () => Promise<string>,
  ): Promise<void> {
    const available = () =>
      vscode.workspace.isTrusted &&
      vscode.workspace.workspaceFolders?.some(
        (current) => current.uri.toString() === selected.uri.toString(),
      );
    if (!available()) return;
    try {
      const content = await prepare();
      if (!available()) return;
      const document = await vscode.workspace.openTextDocument({
        language,
        content,
      });
      await vscode.window.showTextDocument(document, { preview: true });
    } catch (error) {
      const message =
        error instanceof Error ? error.message : "KBeacon preview failed.";
      void vscode.window.showErrorMessage(message);
    }
  }

  subscriptions.push(
    vscode.commands.registerCommand("roslens.newNode", async () => {
      const selected = await folder();
      if (!selected) return;
      const template = await vscode.window.showQuickPick(
        [
          { label: "Python", template: "node_py" },
          { label: "C++", template: "node_cpp" },
        ] as const,
        { placeHolder: "Choose the ROS 2 node language" },
      );
      if (!template) return;
      const name = await vscode.window.showInputBox({
        prompt: "Enter the ROS 2 package name",
        validateInput: (value) =>
          /^[a-z][a-z0-9_]{0,63}$/.test(value)
            ? undefined
            : "Use lowercase letters, digits and underscores.",
      });
      if (!name) return;
      await openPreview(selected, "diff", () =>
        previewGeneration(executable(), selected.uri.fsPath, {
          template: template.template,
          name,
        }),
      );
    }),
    vscode.commands.registerCommand(
      "roslens.generateFromDescription",
      async () => {
        const selected = await folder();
        if (!selected) return;
        const prompt = await vscode.window.showInputBox({
          prompt: "Describe the ROS 2 node, service or action",
          placeHolder:
            "Create a Python node called status_probe in /lab with a 250 ms heartbeat period.",
          validateInput: (value) =>
            value.length > 512 ? "Use at most 512 characters." : undefined,
        });
        if (!prompt?.trim()) return;
        await openPreview(selected, "diff", () =>
          previewGeneration(executable(), selected.uri.fsPath, { prompt }),
        );
      },
    ),
    vscode.commands.registerCommand("roslens.startMigration", async () => {
      const selected = await folder();
      if (!selected) return;
      const pair = await vscode.window.showQuickPick(
        [
          { label: "Humble to Jazzy", from: "humble", to: "jazzy" },
          { label: "Jazzy to Lyrical", from: "jazzy", to: "lyrical" },
        ] as const,
        { placeHolder: "Select the source and target distributions" },
      );
      if (!pair) return;
      await openPreview(selected, "markdown", () =>
        previewMigration(executable(), selected.uri.fsPath, pair.from, pair.to),
      );
    }),
  );
}
