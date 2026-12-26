import { randomBytes } from "node:crypto";
import * as vscode from "vscode";
import type {
  CopilotResult,
  EditorCopilotMessage,
} from "../../web/src/copilot-contract.js" with { "resolution-mode": "import" };

type Request =
  { type: "ready" } | { type: "ask"; id: string; question: string };

function requestFrom(value: unknown): Request | undefined {
  if (!value || typeof value !== "object" || Array.isArray(value)) return;
  const data = value as Record<string, unknown>;
  const fields = Object.keys(data).length;
  if (fields === 1 && data.type === "ready") return { type: "ready" };
  if (
    fields !== 3 ||
    data.type !== "ask" ||
    typeof data.id !== "string" ||
    !/^[\da-f]{8}(?:-[\da-f]{4}){3}-[\da-f]{12}$/.test(data.id) ||
    typeof data.question !== "string" ||
    data.question.length > 4000 ||
    /[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]/.test(data.question)
  )
    return;
  const question = data.question.trim();
  if (question) return { type: "ask", id: data.id, question };
}

function html(webview: vscode.Webview, assets: vscode.Uri): string {
  const nonce = randomBytes(18).toString("base64");
  const resource = (path: string) =>
    webview.asWebviewUri(vscode.Uri.joinPath(assets, path));
  return `<!doctype html>
<html lang="en">
<head>
  <meta charset="utf-8">
  <meta name="viewport" content="width=device-width, initial-scale=1">
  <meta http-equiv="Content-Security-Policy" content="default-src 'none'; base-uri 'none'; form-action 'none'; style-src ${webview.cspSource}; script-src 'nonce-${nonce}'">
  <link rel="stylesheet" href="${resource("copilot.css")}">
  <title>Local Copilot</title>
</head>
<body>
  <div id="root"></div>
  <script nonce="${nonce}" src="${resource("copilot.js")}"></script>
</body>
</html>`;
}

export function registerCopilot(
  context: vscode.ExtensionContext,
  observed: vscode.Event<void>,
  available: () => boolean,
  ask: (question: string) => Promise<CopilotResult>,
): void {
  let panel: vscode.WebviewPanel | undefined;
  const assets = vscode.Uri.joinPath(context.extensionUri, "dist", "copilot");
  context.subscriptions.push(
    vscode.commands.registerCommand("roslens.openCopilot", () => {
      if (panel) {
        panel.reveal();
        return;
      }
      const opened = vscode.window.createWebviewPanel(
        "roslens.copilot",
        "KBeacon Copilot",
        vscode.ViewColumn.Beside,
        { enableScripts: true, localResourceRoots: [assets] },
      );
      panel = opened;
      let lastAvailable: boolean | undefined;
      let busy = false;

      function send(message: EditorCopilotMessage): void {
        if (panel === opened)
          void opened.webview
            .postMessage(message)
            .then(undefined, () => undefined);
      }

      function update(force = false): void {
        const value = available();
        if (force || lastAvailable !== value) {
          lastAvailable = value;
          send({ type: "availability", available: value });
        }
      }

      const changes = observed(() => update());
      const receive = opened.webview.onDidReceiveMessage(
        async (value: unknown) => {
          const request = requestFrom(value);
          if (!request) return;
          if (request.type === "ready") {
            update(true);
            return;
          }
          const { id, question } = request;
          if (busy || !available()) {
            send({ type: "error", id });
            return;
          }
          busy = true;
          try {
            send({ type: "answer", id, result: await ask(question) });
          } catch {
            send({ type: "error", id });
          } finally {
            busy = false;
          }
        },
      );
      opened.onDidDispose(() => {
        panel = undefined;
        receive.dispose();
        changes.dispose();
      });
      opened.webview.html = html(opened.webview, assets);
    }),
    { dispose: () => panel?.dispose() },
  );
}
