import { realpath } from "node:fs/promises";
import * as vscode from "vscode";
import {
  applyDependencyFix,
  previewDependencyFix,
  undoDependencyFix,
  type WorkspaceDiagnostic,
} from "./data.js";

const fixCommand = "roslens.previewDependencyFix";
const diffScheme = "roslens-dependency-diff";

type WorkspaceAccess = {
  diagnostics(folder: vscode.WorkspaceFolder): Promise<WorkspaceDiagnostic[]>;
  localUri(
    folder: vscode.WorkspaceFolder,
    file: string,
  ): Promise<vscode.Uri | undefined>;
  executable(): string;
  changed(folder: vscode.WorkspaceFolder): void;
  output: vscode.OutputChannel;
};

async function requireSaved(...uris: vscode.Uri[]): Promise<void> {
  const targets = new Set(
    await Promise.all(uris.map((uri) => realpath(uri.fsPath))),
  );
  for (const document of vscode.workspace.textDocuments) {
    if (
      !document.isDirty ||
      !["file", "vscode-remote"].includes(document.uri.scheme)
    )
      continue;
    const real = await realpath(document.uri.fsPath).catch(() => undefined);
    if (
      uris.some((uri) => uri.toString() === document.uri.toString()) ||
      (real && targets.has(real))
    )
      throw new Error(
        "Save your changes to the diagnostic source and manifest before applying the fix.",
      );
  }
}

export function registerDependencyFixes(
  context: vscode.ExtensionContext,
  access: WorkspaceAccess,
): void {
  const previews = new Map<string, string>();
  let sequence = 0;
  let reviewing = false;
  const sourceFiles = ["file", "vscode-remote"].map((scheme) => ({
    pattern: "**/CMakeLists.txt",
    scheme,
  }));

  context.subscriptions.push(
    vscode.workspace.registerTextDocumentContentProvider(diffScheme, {
      provideTextDocumentContent: (uri) => previews.get(uri.toString()) ?? "",
    }),
    vscode.languages.registerCodeActionsProvider(
      sourceFiles,
      {
        async provideCodeActions(document, _range, { diagnostics }, token) {
          if (!vscode.workspace.isTrusted || document.isDirty) return [];
          const folder = vscode.workspace.getWorkspaceFolder(document.uri);
          if (!folder) return [];
          const findings = await access.diagnostics(folder);
          if (token.isCancellationRequested || document.isDirty) return [];
          const result: vscode.CodeAction[] = [];
          for (const diagnostic of diagnostics) {
            if (diagnostic.source !== "RosLens workspace") continue;
            for (const finding of findings) {
              if (
                !finding.fixable ||
                diagnostic.code !== finding.code ||
                diagnostic.message !== finding.detail ||
                diagnostic.range.start.line !== finding.line - 1 ||
                diagnostic.range.start.character !== finding.col - 1 ||
                vscode.Uri.joinPath(
                  folder.uri,
                  ...finding.file.split("/"),
                ).toString() !== document.uri.toString()
              )
                continue;
              const action = new vscode.CodeAction(
                `Preview manifest fix (${finding.code})`,
                vscode.CodeActionKind.QuickFix,
              );
              action.diagnostics = [diagnostic];
              action.command = {
                title: action.title,
                command: fixCommand,
                arguments: [folder.uri.toString(), finding],
              };
              result.push(action);
            }
          }
          return result;
        },
      },
      { providedCodeActionKinds: [vscode.CodeActionKind.QuickFix] },
    ),
    vscode.commands.registerCommand(
      fixCommand,
      async (folderKey: string, requested?: WorkspaceDiagnostic) => {
        if (reviewing || !requested || !vscode.workspace.isTrusted) return;
        const folder = vscode.workspace.workspaceFolders?.find(
          ({ uri }) => uri.toString() === folderKey,
        );
        if (!folder) return;
        reviewing = true;
        let reviewUri: vscode.Uri | undefined;
        try {
          const finding = (await access.diagnostics(folder)).find(
            (item) =>
              item.fixable &&
              item.code === requested.code &&
              item.detail === requested.detail &&
              item.file === requested.file &&
              item.line === requested.line &&
              item.col === requested.col,
          );
          if (!finding)
            throw new Error(
              "Refresh the workspace diagnostics before reviewing this fix.",
            );
          const [source, manifest] = await Promise.all([
            access.localUri(folder, finding.file),
            access.localUri(folder, finding.manifest),
          ]);
          if (!source || !manifest)
            throw new Error(
              "The dependency fix must stay inside the workspace.",
            );
          await requireSaved(source, manifest);
          const executable = access.executable();
          const preview = await previewDependencyFix(
            executable,
            folder.uri.fsPath,
            finding,
          );
          reviewUri = vscode.Uri.from({
            scheme: diffScheme,
            path: `/package-${++sequence}.diff`,
          });
          previews.set(reviewUri.toString(), preview.diff);
          const document = await vscode.workspace.openTextDocument(reviewUri);
          await vscode.window.showTextDocument(document, { preview: true });

          const confirmation = await vscode.window.showInformationMessage(
            `Review the diff for ${finding.manifest}.`,
            "Apply reviewed fix",
          );
          if (
            confirmation !== "Apply reviewed fix" ||
            !vscode.workspace.isTrusted
          )
            return;
          await requireSaved(source, manifest);
          const token = await applyDependencyFix(
            executable,
            folder.uri.fsPath,
            finding,
            preview.digest,
          );
          access.output.appendLine(
            `Dependency fix applied to ${finding.manifest}. Undo token ${token}`,
          );
          access.changed(folder);

          const undo = await vscode.window.showInformationMessage(
            `Updated ${finding.manifest}.`,
            "Undo dependency fix",
          );
          if (undo !== "Undo dependency fix" || !vscode.workspace.isTrusted)
            return;
          await requireSaved(manifest);
          await undoDependencyFix(executable, folder.uri.fsPath, token);
          access.changed(folder);
        } catch (error) {
          void vscode.window.showErrorMessage(
            error instanceof Error
              ? error.message
              : "The dependency fix failed.",
          );
        } finally {
          if (reviewUri) previews.delete(reviewUri.toString());
          reviewing = false;
        }
      },
    ),
  );
}
