const assert = require("node:assert/strict");
const Module = require("node:module");
const test = require("node:test");

function editor() {
  const messages = [];
  let receiver;
  let changed;
  let open;
  let dispose;
  let resources;
  let reveals = 0;
  const disposable = () => ({ dispose() {} });
  const webview = {
    cspSource: "https://vscode.fixture",
    asWebviewUri: (uri) => `https://vscode.fixture${uri}`,
    postMessage: async (message) => {
      messages.push(message);
    },
    onDidReceiveMessage(handler) {
      receiver = handler;
      return {
        dispose: () => {
          receiver = undefined;
        },
      };
    },
  };
  const vscode = {
    Uri: { joinPath: (...paths) => paths.join("/") },
    ViewColumn: { Beside: 2 },
    commands: {
      registerCommand(name, handler) {
        assert.equal(name, "roslens.openCopilot");
        open = handler;
        return disposable();
      },
    },
    window: {
      createWebviewPanel(_name, _title, _column, options) {
        resources = options;
        return {
          webview,
          onDidDispose(handler) {
            dispose = handler;
          },
          reveal() {
            reveals++;
          },
          dispose() {
            dispose();
          },
        };
      },
    },
  };
  const load = Module._load;
  let register;
  try {
    Module._load = (id, ...args) =>
      id === "vscode" ? vscode : load(id, ...args);
    register =
      require("../dist/packages/lens-vscode/src/copilot.js").registerCopilot;
  } finally {
    Module._load = load;
  }
  const context = { extensionUri: "/extension", subscriptions: [] };
  return {
    register(available, ask) {
      register(
        context,
        (handler) => {
          changed = handler;
          return {
            dispose: () => {
              changed = undefined;
            },
          };
        },
        available,
        ask,
      );
    },
    open: () => open(),
    dispose: () => context.subscriptions.at(-1).dispose(),
    receive: (message) => receiver?.(message),
    refresh: () => changed?.(),
    messages,
    webview,
    resources: () => resources,
    reveals: () => reveals,
  };
}

test("limits Copilot webview resources and accepts only bounded questions", async () => {
  const id = "b18b30a5-5081-4701-a84c-56a346caf78a";
  const other = "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb";
  const view = editor();
  const pending = Promise.withResolvers();
  let available = false;
  const questions = [];
  view.register(
    () => available,
    async (question) => {
      questions.push(question);
      return pending.promise;
    },
  );
  view.open();
  view.open();
  assert.equal(view.reveals(), 1);
  assert.deepEqual(view.resources(), {
    enableScripts: true,
    localResourceRoots: ["/extension/dist/copilot"],
  });
  const { html } = view.webview;
  assert.match(html, /default-src 'none'; base-uri 'none'; form-action 'none'/);
  const nonce = /script-src 'nonce-([^']+)'/.exec(html)[1];
  assert.ok(
    html.includes(
      `<script nonce="${nonce}" src="https://vscode.fixture/extension/dist/copilot/copilot.js">`,
    ),
  );
  assert.ok(
    html.includes(
      'href="https://vscode.fixture/extension/dist/copilot/copilot.css"',
    ),
  );

  await view.receive({ type: "ready" });
  assert.deepEqual(view.messages, [{ type: "availability", available: false }]);
  await view.receive({ type: "ask", id, question: "No observation" });
  assert.deepEqual(view.messages.at(-1), { type: "error", id });
  available = true;
  view.refresh();
  assert.deepEqual(view.messages.at(-1), {
    type: "availability",
    available: true,
  });

  for (const invalid of [
    null,
    ["ask", id, "question"],
    { type: "ask", id, question: " ", source: "unobserved" },
    { type: "ask", id, question: "Try provider", local_only: false },
    { type: "ask", id, question: "Try notes", workspace_notes: true },
    {
      type: "ask",
      id,
      question: "https request",
      origin: "https://other.example",
    },
    { type: "ask", id: "short", question: "wrong ID" },
    { type: "ask", id, question: "x".repeat(4001) },
    { type: "ask", id, question: "nul\u0000" },
    { type: "ask", id, question: "   " },
  ])
    await view.receive(invalid);
  assert.deepEqual(questions, []);
  const first = view.receive({
    type: "ask",
    id,
    question: "  Explain QOS-001\n",
  });
  await view.receive({ type: "ask", id: other, question: "Ask concurrently" });
  assert.deepEqual(questions, ["Explain QOS-001"]);
  assert.deepEqual(view.messages.at(-1), { type: "error", id: other });

  pending.resolve({ answer: "Observed evidence" });
  await first;
  assert.deepEqual(view.messages.at(-1), {
    type: "answer",
    id,
    result: { answer: "Observed evidence" },
  });
  view.dispose();
  assert.equal(view.receive({ type: "ready" }), undefined);
});
