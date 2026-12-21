const assert = require("node:assert/strict");
const { cp, mkdtemp, readFile, rm, writeFile } = require("node:fs/promises");
const Module = require("node:module");
const { tmpdir } = require("node:os");
const path = require("node:path");
const test = require("node:test");
const {
  parseWorkspaceDiagnostics,
  scanWorkspace,
} = require("../dist/packages/lens-vscode/src/data.js");

function uri(fsPath, scheme = "file") {
  return { fsPath, scheme, toString: () => `${scheme}://${fsPath}` };
}

function host(folder) {
  const registered = {};
  const disposable = { dispose() {} };
  const workspace = {
    isTrusted: true,
    textDocuments: [],
    workspaceFolders: [folder],
    getWorkspaceFolder: () => folder,
    registerTextDocumentContentProvider(_scheme, provider) {
      registered.content = provider;
      return disposable;
    },
    openTextDocument: async (requested) => ({
      text: registered.content.provideTextDocumentContent(requested),
    }),
  };
  const window = {
    showTextDocument: async ({ text }) => {
      registered.preview = text;
    },
    async showInformationMessage(_text, button) {
      return registered.confirm?.(button);
    },
    async showErrorMessage(message) {
      registered.errors.push(message);
    },
  };
  const mock = {
    Uri: {
      from: ({ scheme, path }) => uri(path, scheme),
      joinPath: (parent, ...parts) => uri(path.join(parent.fsPath, ...parts)),
    },
    CodeAction: class {
      constructor(title, kind) {
        Object.assign(this, { title, kind });
      }
    },
    CodeActionKind: { QuickFix: "quickfix" },
    workspace,
    window,
    commands: {
      registerCommand(_name, handler) {
        registered.command = handler;
        return disposable;
      },
    },
    languages: {
      registerCodeActionsProvider(_sources, provider) {
        registered.provider = provider;
        return disposable;
      },
    },
  };
  registered.errors = [];
  const load = Module._load;
  Module._load = function (name, ...args) {
    return name === "vscode" ? mock : load.call(this, name, ...args);
  };
  try {
    registered.register =
      require("../dist/packages/lens-vscode/src/dependency-fix.js").registerDependencyFixes;
  } finally {
    Module._load = load;
  }
  return {
    ...registered,
    workspace,
    get state() {
      return registered;
    },
  };
}

test(
  "Quick Fix confirms, guards, and reverses a real CLI manifest patch",
  {
    skip: !process.env.ROSLENS_TEST_EXECUTABLE,
  },
  async (t) => {
    const root = await mkdtemp(path.join(tmpdir(), "lens-dependency-fix-"));
    t.after(() => rm(root, { recursive: true, force: true }));
    await cp(path.join(__dirname, "../../../fixtures/ws_dep_checks"), root, {
      recursive: true,
    });
    const executable = process.env.ROSLENS_TEST_EXECUTABLE;
    const [finding] = parseWorkspaceDiagnostics(
      await scanWorkspace(executable, root, "diagnose"),
    );
    assert.equal(finding.fixable, true);
    const folder = { uri: uri(root) };
    const { register, workspace, state } = host(folder);
    const document = {
      uri: uri(path.join(root, finding.file)),
      isDirty: false,
    };
    const manifest = uri(path.join(root, finding.manifest));
    const original = await readFile(manifest.fsPath, "utf8");
    const messages = [];
    register(
      { subscriptions: [] },
      {
        diagnostics: async () => [finding],
        localUri: async (_folder, file) => uri(path.join(root, file)),
        executable: () => executable,
        changed() {},
        output: { appendLine: (message) => messages.push(message) },
      },
    );
    const diagnostic = {
      source: "RosLens workspace",
      code: finding.code,
      message: finding.detail,
      range: { start: { line: finding.line - 1, character: finding.col - 1 } },
    };
    async function actions() {
      return state.provider.provideCodeActions(
        document,
        {},
        { diagnostics: [diagnostic] },
        { isCancellationRequested: false },
      );
    }
    workspace.isTrusted = false;
    assert.deepEqual(await actions(), []);
    workspace.isTrusted = true;
    const [action] = await actions();
    assert.equal(action.kind, "quickfix");
    const run = () => state.command(...action.command.arguments);

    await run();
    assert.match(
      state.preview,
      /\+  <build_depend>healthy_interfaces<\/build_depend>/,
    );
    assert.equal(await readFile(manifest.fsPath, "utf8"), original);

    state.confirm = (button) => {
      workspace.textDocuments.push({ uri: manifest, isDirty: true });
      return button;
    };
    await run();
    assert.match(state.errors.pop(), /Save your changes/);
    assert.equal(await readFile(manifest.fsPath, "utf8"), original);
    workspace.textDocuments.length = 0;

    const source = await readFile(document.uri.fsPath, "utf8");
    state.confirm = async (button) => {
      await writeFile(
        document.uri.fsPath,
        `${source}\n# changed while reviewing\n`,
      );
      return button;
    };
    await run();
    assert.match(state.errors.pop(), /workspace command failed/);
    assert.equal(await readFile(manifest.fsPath, "utf8"), original);
    await writeFile(document.uri.fsPath, source);

    state.confirm = async (button) => {
      const current = await readFile(manifest.fsPath, "utf8");
      if (button === "Apply reviewed fix") assert.equal(current, original);
      else
        assert.match(
          current,
          /<build_depend>healthy_interfaces<\/build_depend>/,
        );
      return button;
    };
    await run();
    assert.deepEqual(state.errors, []);
    assert.equal(await readFile(manifest.fsPath, "utf8"), original);
    assert.match(messages[0], /Undo token [0-9a-f]{32}$/);
  },
);
