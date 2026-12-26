import { realpath } from "node:fs/promises";
import path from "node:path";
import * as vscode from "vscode";
import { registerAuthoring } from "./authoring.js";
import { registerCopilot } from "./copilot.js";
import { registerDependencyFixes } from "./dependency-fix.js";
import { LocalServer } from "./local-server.js";
import {
  Api,
  absoluteTopic,
  findingsInSelection,
  isFresh,
  launchLensEntity,
  lensKinds,
  lensText,
  parseFindings,
  parseGraph,
  parseScan,
  parseWorkspaceDiagnostics,
  reliability,
  scanWorkspace,
  serverOrigin,
  terminalEvidenceLinks,
  topicEvidence,
  topicReferences,
  utf16Column,
  workspacePath,
  type Anchor,
  type Graph,
  type Live,
  type Scan,
  type WorkspaceDiagnostic,
} from "./data.js";

const section = "roslens";
const defaultOrigin = "http://127.0.0.1:7777";
const selectDocuments = ["python", "cpp", "c"].flatMap((language) =>
  ["file", "vscode-remote"].map((scheme) => ({ language, scheme })),
);

type Indexed = { scan: Scan; graph: Graph; diagnostics: WorkspaceDiagnostic[] };
type Row = vscode.TreeItem & { children?: Row[] };
type ExplanationLink = vscode.TerminalLink & { text: string; source: string };

function config(): vscode.WorkspaceConfiguration {
  return vscode.workspace.getConfiguration(section);
}

function refreshPeriod(): number {
  const period = config().get<number>("refreshIntervalMs", 5000);
  return Number.isFinite(period)
    ? Math.max(1000, Math.min(60000, period))
    : 5000;
}

function anchoredPosition(ref: Anchor): vscode.Position {
  return new vscode.Position(ref.line - 1, ref.col - 1);
}

async function localUri(
  folder: vscode.WorkspaceFolder,
  ref: string,
): Promise<vscode.Uri | undefined> {
  if (!workspacePath(ref)) return;
  const candidate = vscode.Uri.joinPath(folder.uri, ...ref.split("/"));
  try {
    const [root, file] = await Promise.all([
      realpath(folder.uri.fsPath),
      realpath(candidate.fsPath),
    ]);
    const relative = path.relative(root, file);
    if (
      relative === "" ||
      relative === ".." ||
      relative.startsWith(`..${path.sep}`) ||
      path.isAbsolute(relative)
    )
      return;
    return candidate;
  } catch {
    return undefined;
  }
}

function selectedTopic(
  document: vscode.TextDocument,
  at: vscode.Position,
): string | undefined {
  if (document.isDirty) return;
  const line = document.lineAt(at.line).text;
  const literals = /(["'])(\/[A-Za-z_][A-Za-z_\d/]*?)\1/g;
  for (const match of line.matchAll(literals)) {
    const name = match[2];
    if (
      name &&
      absoluteTopic(name) &&
      at.character > match.index &&
      at.character < match.index + match[0].length - 1
    )
      return name;
  }
  return;
}

async function jump(uri: vscode.Uri, ref: Anchor): Promise<void> {
  const document = await vscode.workspace.openTextDocument(uri);
  const line = document.validatePosition(
    new vscode.Position(ref.line - 1, 0),
  ).line;
  const at = new vscode.Position(
    line,
    utf16Column(document.lineAt(line).text, ref.col),
  );
  await vscode.window.showTextDocument(document, {
    selection: new vscode.Range(at, at),
  });
}

function row(
  label: string,
  description?: string,
  command?: vscode.Command,
): Row {
  const item = new vscode.TreeItem(label);
  item.description = description;
  item.command = command;
  return item;
}

function localCommand(command: string, ...args: unknown[]): vscode.Command {
  return {
    title: "KBeacon",
    command: `${section}.${command}`,
    arguments: args,
  };
}

class View implements vscode.TreeDataProvider<Row>, vscode.Disposable {
  private readonly update = new vscode.EventEmitter<void>();
  readonly onDidChangeTreeData = this.update.event;

  constructor(private readonly items: () => Promise<Row[]> | Row[]) {}

  async getChildren(item?: Row): Promise<Row[]> {
    return item ? (item.children ?? []) : this.items();
  }
  getTreeItem(item: Row): Row {
    return item;
  }
  refresh(): void {
    this.update.fire();
  }
  dispose(): void {
    this.update.dispose();
  }
}

export function activate(context: vscode.ExtensionContext): void {
  if (!vscode.workspace.isTrusted) {
    const grant = vscode.workspace.onDidGrantWorkspaceTrust(() => {
      grant.dispose();
      activate(context);
    });
    context.subscriptions.push(grant);
    return;
  }
  const status = vscode.window.createStatusBarItem(
    vscode.StatusBarAlignment.Left,
  );
  const output = vscode.window.createOutputChannel("KBeacon");
  const diagnostics = vscode.languages.createDiagnosticCollection("RosLens");
  const lensChanged = new vscode.EventEmitter<void>();
  const index = new Map<string, Promise<Indexed | undefined>>();
  const views: View[] = [];
  const localServer = new LocalServer();
  let api: Api | undefined;
  let connectionVersion = 0;
  let timer: NodeJS.Timeout | undefined;
  let observation: Live | undefined;
  let staticError = false;
  let statusSummary = "Disconnected";
  let doctorScore: number | undefined;
  let publishingVersion = 0;

  status.command = "roslens.showLiveGraph";
  status.name = "KBeacon connection";
  status.show();
  registerAuthoring(context.subscriptions, () =>
    config().get("lensExecutable", "lens"),
  );

  function repaint(): void {
    status.text = `$(pulse) KBeacon ${statusSummary}${doctorScore === undefined ? "" : ` · ${doctorScore}/100`}`;
    status.tooltip = "Open the KBeacon graph";
    lensChanged.fire();
    for (const view of views) view.refresh();
  }

  function folders(): readonly vscode.WorkspaceFolder[] {
    return vscode.workspace.workspaceFolders ?? [];
  }

  function indexed(
    folder: vscode.WorkspaceFolder,
  ): Promise<Indexed | undefined> {
    if (
      !vscode.workspace.isTrusted ||
      !["file", "vscode-remote"].includes(folder.uri.scheme)
    )
      return Promise.resolve(undefined);
    const key = folder.uri.toString();
    const existing = index.get(key);
    if (existing) return existing;
    const executable = config().get("lensExecutable", "lens");
    const started = Promise.all([
      scanWorkspace(executable, folder.uri.fsPath, "scan"),
      scanWorkspace(executable, folder.uri.fsPath, "graph"),
      scanWorkspace(executable, folder.uri.fsPath, "diagnose").catch(
        () => undefined,
      ),
    ])
      .then(([scan, graph, diagnostics]) => ({
        scan: parseScan(scan),
        graph: parseGraph(graph),
        diagnostics: parseWorkspaceDiagnostics(diagnostics),
      }))
      .catch(() => {
        staticError = true;
        return undefined;
      });
    index.set(key, started);
    return started;
  }

  async function indexedFolders(): Promise<
    Array<{ folder: vscode.WorkspaceFolder; data: Indexed }>
  > {
    const loaded = await Promise.all(
      folders().map(async (folder) => ({
        folder,
        data: await indexed(folder),
      })),
    );
    return loaded.flatMap(({ folder, data }) =>
      data ? [{ folder, data }] : [],
    );
  }

  function current(): { snapshot: Live["snapshot"]; fresh: boolean } {
    const snapshot = observation?.snapshot ?? null;
    return {
      snapshot,
      fresh: snapshot !== null && isFresh(snapshot, refreshPeriod()),
    };
  }

  registerCopilot(
    context,
    lensChanged.event,
    () => api !== undefined && current().fresh,
    async (question) => {
      const connected = api;
      const { snapshot, fresh } = current();
      if (!connected || !snapshot || !fresh)
        throw new Error("No fresh ROS observation");
      const answer = await connected.askCopilot(snapshot.source_id, question);
      const latest = current();
      if (
        !latest.fresh ||
        connected !== api ||
        latest.snapshot?.source_id !== snapshot.source_id
      )
        throw new Error("The ROS observation changed");
      return answer;
    },
  );

  function showFinding(finding: NonNullable<Live>["findings"][number]): void {
    output.appendLine(`${finding.rule_id} · ${finding.title}`);
    output.appendLine(finding.summary);
    if (finding.entities.length)
      output.appendLine(`Observed entities: ${finding.entities.join(", ")}`);
    for (const title of finding.fixTitles)
      output.appendLine(`Suggested fix: ${title}`);
    output.appendLine("");
    output.show(true);
  }

  async function chooseFinding(
    findings: Live["findings"],
    placeHolder: string,
  ) {
    const item = await vscode.window.showQuickPick(
      findings.map((finding) => ({
        label: finding.title,
        description: finding.rule_id,
        finding,
      })),
      { placeHolder },
    );
    return item?.finding;
  }

  async function explainSelection(text: string): Promise<void> {
    const source = observation?.snapshot?.source_id;
    const findings = findingsInSelection(observation?.findings ?? [], text);
    if (!findings.length) {
      void vscode.window.showInformationMessage(
        "No observed finding matches this text.",
      );
      return;
    }
    const finding =
      findings.length === 1
        ? findings[0]
        : await chooseFinding(findings, "Select a matching finding");
    if (finding && source === observation?.snapshot?.source_id)
      showFinding(finding);
  }

  async function publishProblems(): Promise<void> {
    const version = ++publishingVersion;
    const batches = new Map<
      string,
      { uri: vscode.Uri; values: vscode.Diagnostic[] }
    >();
    function add(uri: vscode.Uri, note: vscode.Diagnostic): void {
      const key = uri.toString();
      const group = batches.get(key) ?? { uri, values: [] };
      group.values.push(note);
      batches.set(key, group);
    }
    for (const { folder, data } of await indexedFolders()) {
      for (const issue of [...data.scan.issues, ...data.graph.issues]) {
        const uri = await localUri(folder, issue.path);
        if (!uri) continue;
        const point = new vscode.Position(0, 0);
        const note = new vscode.Diagnostic(
          new vscode.Range(point, point),
          issue.detail,
          vscode.DiagnosticSeverity.Warning,
        );
        note.code = issue.code;
        note.source = "RosLens workspace";
        add(uri, note);
      }
      for (const diagnostic of data.diagnostics) {
        const uri = await localUri(folder, diagnostic.file);
        if (
          !uri ||
          vscode.workspace.textDocuments.some(
            (document) =>
              document.uri.toString() === uri.toString() && document.isDirty,
          )
        )
          continue;
        const at = anchoredPosition(diagnostic);
        const note = new vscode.Diagnostic(
          new vscode.Range(at, at),
          diagnostic.detail,
          diagnostic.severity === "warning"
            ? vscode.DiagnosticSeverity.Warning
            : diagnostic.severity === "info"
              ? vscode.DiagnosticSeverity.Information
              : vscode.DiagnosticSeverity.Error,
        );
        note.code = diagnostic.code;
        note.source = "RosLens workspace";
        add(uri, note);
      }
      if (!current().fresh) continue;
      const knownAnchors = new Set(
        data.graph.entities.map(
          (entity) => `${entity.file}:${entity.line}:${entity.col}`,
        ),
      );
      for (const finding of observation?.findings ?? []) {
        for (const ref of finding.refs) {
          if (!knownAnchors.has(`${ref.file}:${ref.line}:${ref.col}`)) continue;
          const uri = await localUri(folder, ref.file);
          if (
            !uri ||
            vscode.workspace.textDocuments.some(
              (doc) => doc.uri.toString() === uri.toString() && doc.isDirty,
            )
          )
            continue;
          const at = anchoredPosition(ref);
          const severity =
            finding.severity === "critical" || finding.severity === "error"
              ? vscode.DiagnosticSeverity.Error
              : finding.severity === "warning"
                ? vscode.DiagnosticSeverity.Warning
                : vscode.DiagnosticSeverity.Information;
          const note = new vscode.Diagnostic(
            new vscode.Range(at, at),
            finding.summary,
            severity,
          );
          note.code = finding.rule_id;
          note.source = "RosLens live";
          add(uri, note);
        }
      }
    }
    if (version === publishingVersion) {
      diagnostics.clear();
      diagnostics.set(
        Array.from(batches.values(), ({ uri, values }) => [uri, values]),
      );
    }
  }

  function invalidate(folder?: vscode.WorkspaceFolder): void {
    if (folder) index.delete(folder.uri.toString());
    else index.clear();
    staticError = false;
    repaint();
    void publishProblems();
  }

  function stop(): void {
    connectionVersion++;
    if (timer) clearTimeout(timer);
    timer = undefined;
    api = undefined;
    observation = undefined;
    doctorScore = undefined;
    statusSummary = "Disconnected";
    publishingVersion++;
  }

  async function poll(connected: Api, version: number): Promise<void> {
    try {
      const value = await connected.live();
      if (version !== connectionVersion) return;
      if (value.snapshot?.source_id !== observation?.snapshot?.source_id)
        doctorScore = undefined;
      observation = value;
      statusSummary = value.snapshot
        ? current().fresh
          ? "Connected"
          : "Stale"
        : "Waiting for observations";
    } catch {
      if (version !== connectionVersion) return;
      observation = undefined;
      doctorScore = undefined;
      statusSummary = "Server unavailable";
    }
    repaint();
    if (
      index.size > 0 ||
      observation?.findings.some((finding) => finding.refs.length)
    )
      void publishProblems();
    timer = setTimeout(() => void poll(connected, version), refreshPeriod());
  }

  async function connect(manual: boolean): Promise<void> {
    stop();
    if (index.size > 0) void publishProblems();
    const version = connectionVersion;
    try {
      const origin = serverOrigin(config().get("serverUrl", defaultOrigin));
      const autoStart = config().get("autoStart", false);
      localServer.stopUnless(autoStart ? origin.origin : undefined);
      if (
        !manual &&
        !["localhost", "127.0.0.1", "[::1]"].includes(origin.hostname)
      ) {
        statusSummary = "Connect to remote";
        repaint();
        return;
      }
      const token = await context.secrets.get(`roslens.token:${origin.origin}`);
      if (version !== connectionVersion) return;
      if (token) localServer.stopUnless();
      api = new Api(origin, token);
      statusSummary = "Connecting";
      repaint();
      if (autoStart && !token) {
        const root = folders().length === 1 ? folders()[0]?.uri : undefined;
        const storage = context.storageUri ?? context.globalStorageUri;
        await localServer
          .start(
            origin,
            config().get("lensExecutable", "lens"),
            storage.fsPath,
            root && ["file", "vscode-remote"].includes(root.scheme)
              ? root.fsPath
              : undefined,
            () => version === connectionVersion,
          )
          .catch(() => undefined);
      }
      if (version !== connectionVersion || !api) return;
      await poll(api, version);
    } catch {
      if (version !== connectionVersion) return;
      statusSummary = "Invalid server origin";
      repaint();
    }
  }

  async function token(clear: boolean): Promise<void> {
    try {
      const origin = serverOrigin(config().get("serverUrl", defaultOrigin));
      const key = `roslens.token:${origin.origin}`;
      if (clear) await context.secrets.delete(key);
      else {
        const secret = await vscode.window.showInputBox({
          password: true,
          ignoreFocusOut: true,
          prompt: `Bearer token for ${origin.origin}`,
        });
        if (secret === undefined) return;
        const value = secret.trim();
        if (!value || !/^[\x21-\x7e]+$/.test(value)) {
          void vscode.window.showErrorMessage(
            "Enter a valid server bearer token.",
          );
          return;
        }
        await context.secrets.store(key, value);
      }
      await connect(true);
    } catch {
      void vscode.window.showErrorMessage(
        "KBeacon could not update the server credential.",
      );
    }
  }

  async function runDoctor(): Promise<void> {
    if (!api) {
      void vscode.window.showInformationMessage(
        "Connect to a Lens server before running Doctor.",
      );
      return;
    }
    const version = connectionVersion;
    try {
      const raw = await api.request(
        "/api/v1/doctor/run",
        observation?.snapshot?.source_id,
      );
      if (version !== connectionVersion) return;
      if (!raw || typeof raw !== "object") {
        void vscode.window.showInformationMessage(
          "The Lens server has no observation to diagnose.",
        );
        return;
      }
      const report = raw as { score?: unknown; findings?: unknown };
      if (
        typeof report.score !== "number" ||
        !Number.isFinite(report.score) ||
        report.score < 0 ||
        report.score > 100
      )
        throw new Error("invalid score");
      doctorScore = report.score;
      const findings = parseFindings(report.findings);
      output.appendLine(
        `Doctor · ${doctorScore}/100 · ${findings.length} ${findings.length === 1 ? "finding" : "findings"}`,
      );
      for (const finding of findings)
        output.appendLine(`${finding.rule_id} · ${finding.title}`);
      output.show(true);
      repaint();
    } catch {
      void vscode.window.showErrorMessage(
        "KBeacon could not run Doctor on the current observation.",
      );
    }
  }

  async function openGraph(): Promise<void> {
    if (!api) {
      await connect(true);
      if (!api) return;
    }
    try {
      const external = await vscode.env.asExternalUri(
        vscode.Uri.parse(api.origin.href),
      );
      await vscode.env.openExternal(external);
    } catch {
      void vscode.window.showErrorMessage(
        "KBeacon could not open the dashboard.",
      );
    }
  }

  function view(id: string, makeRows: () => Promise<Row[]> | Row[]): void {
    const provider = new View(makeRows);
    views.push(provider);
    context.subscriptions.push(
      provider,
      vscode.window.registerTreeDataProvider(`${section}.${id}`, provider),
    );
  }

  const staticEmpty = () => [
    row(
      staticError
        ? "Workspace evidence unavailable"
        : "No indexed ROS workspaces",
    ),
  ];
  view("packages", async () => {
    const items = (await indexedFolders()).flatMap(({ folder, data }) =>
      data.scan.packages.map(({ name, manifest }) =>
        row(
          name,
          folder.name,
          localCommand("jump", folder.uri.toString(), {
            file: manifest,
            line: 1,
            col: 1,
          }),
        ),
      ),
    );
    return items.length ? items : staticEmpty();
  });
  view("staticGraph", async () => {
    const items = (await indexedFolders()).flatMap(({ folder, data }) =>
      data.graph.entities.map((entity) =>
        row(
          entity.name ?? entity.expression,
          `${entity.kind} · ${entity.file}:${entity.line}`,
          localCommand("jump", folder.uri.toString(), entity),
        ),
      ),
    );
    return items.length ? items : staticEmpty();
  });
  view("liveGraph", () => {
    const { snapshot, fresh } = current();
    if (!snapshot) return [row(statusSummary)];
    return [
      row(snapshot.source_id, fresh ? "Observed source" : "Stale snapshot"),
      ...snapshot.nodes.map((node) => row(node.fqn, "Node")),
      ...snapshot.topics.map((topic) =>
        row(
          topic.name,
          topic.rate === null ? "Topic" : `${topic.rate.toFixed(1)} Hz`,
          localCommand("inspect", topic.name),
        ),
      ),
    ];
  });
  view("findings", () => {
    if (!observation?.snapshot) return [row(statusSummary)];
    const items = observation.findings.map((finding) =>
      row(
        finding.title,
        `${finding.rule_id} · ${finding.severity}`,
        localCommand("openFinding", finding.id),
      ),
    );
    return items.length ? items : [row("No findings reported")];
  });
  view("bags", async () => {
    const connected = api;
    if (!connected) return [row("Connect to a Lens server")];
    try {
      const bags = await connected.bags();
      if (connected !== api) return [];
      if (bags === null)
        return [row("Recording analysis unavailable", "Requires --bag-root")];
      if (!bags.length)
        return [
          row("No indexed recordings", "Index a recording in the dashboard"),
        ];
      return bags.map((bag) => {
        const item = row(
          bag.label,
          `${bag.storage} · ${bag.duration_s.toFixed(1)} s · ${bag.topics.length} topics`,
        );
        item.id = `recording:${bag.id}`;
        item.children = bag.topics
          .slice(0, 200)
          .map((topic) =>
            row(
              topic.name,
              [
                topic.type,
                `${topic.count.toLocaleString()} messages`,
                topic.rate_hz == null
                  ? undefined
                  : `${topic.rate_hz.toFixed(1)} Hz`,
              ]
                .filter(Boolean)
                .join(" · "),
            ),
          );
        if (bag.topics.length > 200)
          item.children.push(row("Showing the first 200 topics"));
        item.children.push(
          ...bag.issues.slice(0, 20).map((issue) => row(issue)),
        );
        if (item.children.length)
          item.collapsibleState = vscode.TreeItemCollapsibleState.Collapsed;
        return item;
      });
    } catch {
      return connected === api
        ? [row("Could not read indexed recordings")]
        : [];
    }
  });

  async function references(
    document: vscode.TextDocument,
    at: vscode.Position,
    cancellation?: vscode.CancellationToken,
  ): Promise<vscode.Location[]> {
    const name = selectedTopic(document, at);
    if (!name) return [];
    const locations: vscode.Location[] = [];
    for (const { folder, data } of await indexedFolders()) {
      for (const entity of topicReferences(data.graph, name)) {
        if (cancellation?.isCancellationRequested) return [];
        const uri = await localUri(folder, entity.file);
        if (
          uri &&
          !vscode.workspace.textDocuments.some(
            (open) => open.uri.toString() === uri.toString() && open.isDirty,
          )
        ) {
          locations.push(
            new vscode.Location(uri, new vscode.Position(entity.line - 1, 0)),
          );
        }
      }
    }
    return locations;
  }

  const commands: Record<string, (...args: any[]) => unknown> = {
    connect: () => connect(true),
    setToken: () => token(false),
    clearToken: () => token(true),
    runDoctor,
    showLiveGraph: openGraph,
    refreshWorkspace: () => invalidate(),
    jump: async (key: string, ref: Anchor) => {
      const folder = folders().find((item) => item.uri.toString() === key);
      if (
        !folder ||
        !ref ||
        !Number.isSafeInteger(ref.line) ||
        !Number.isSafeInteger(ref.col) ||
        ref.line < 1 ||
        ref.col < 1 ||
        typeof ref.file !== "string"
      )
        return;
      const uri = await localUri(folder, ref.file);
      if (uri) await jump(uri, ref);
    },
    openFinding: async (id?: string) => {
      const findings = observation?.findings ?? [];
      const finding =
        id === undefined
          ? await chooseFinding(findings, "Select an observed finding")
          : findings.find((item) => item.id === id);
      if (finding) showFinding(finding);
    },
    explainSelection: async () => {
      const editor = vscode.window.activeTextEditor;
      if (editor && !editor.selection.isEmpty) {
        const start = editor.selection.start;
        const end = editor.document.positionAt(
          Math.min(
            editor.document.offsetAt(start) + 4096,
            editor.document.offsetAt(editor.selection.end),
          ),
        );
        await explainSelection(
          editor.document.getText(new vscode.Range(start, end)),
        );
        return;
      }
      const text = await vscode.window.showInputBox({
        prompt: "Enter a ROS rule ID, topic name or terminal error excerpt",
        validateInput: (value) =>
          value.length > 4096 ? "Use at most 4096 characters." : undefined,
      });
      if (text) await explainSelection(text);
    },
    inspect: async (name?: string, kind?: string) => {
      if (!name || !absoluteTopic(name)) return;
      const { snapshot, fresh } = current();
      if (!snapshot) {
        void vscode.window.showInformationMessage(
          "The Lens server has no ROS observation.",
        );
        return;
      }
      const isService = kind === "service" || kind === "client";
      if (isService || kind === "action_server" || kind === "action_client") {
        const item = (isService ? snapshot.services : snapshot.actions).find(
          (item) => item.name === name,
        );
        if (item) {
          output.appendLine(
            `${name} · ${fresh ? "Observed" : "Stale"} · ${snapshot.source_id}`,
          );
          output.appendLine(item.types.join(", ") || "Type unavailable");
          output.appendLine("");
          output.show(true);
        }
        return;
      }
      const topic = topicEvidence(snapshot, name);
      if (!topic) return;
      output.appendLine(
        `${name} · ${fresh ? "Observed" : "Stale"} · ${snapshot.source_id}`,
      );
      if (topic.types.length) output.appendLine(topic.types.join(", "));
      output.appendLine(
        `${topic.pubs.length} publishers · ${topic.subs.length} subscriptions`,
      );
      const findings =
        observation?.findings.filter((finding) =>
          finding.entities.includes(name),
        ) ?? [];
      for (const finding of findings)
        output.appendLine(`${finding.rule_id} · ${finding.summary}`);
      output.appendLine("");
      output.show(true);
    },
    topicReferences: async () => {
      const editor = vscode.window.activeTextEditor;
      if (!editor) return;
      const {
        document,
        selection: { active },
      } = editor;
      const locations = await references(document, active);
      if (locations.length)
        await vscode.commands.executeCommand(
          "editor.action.showReferences",
          document.uri,
          active,
          locations,
        );
      else
        void vscode.window.showInformationMessage(
          "No indexed publisher or subscriber references for this selection.",
        );
    },
  };
  for (const [name, callback] of Object.entries(commands))
    context.subscriptions.push(
      vscode.commands.registerCommand(`${section}.${name}`, callback),
    );

  registerDependencyFixes(context, {
    diagnostics: async (folder) => (await indexed(folder))?.diagnostics ?? [],
    localUri,
    executable: () => config().get("lensExecutable", "lens"),
    changed: invalidate,
    output,
  });

  context.subscriptions.push(
    status,
    output,
    diagnostics,
    lensChanged,
    {
      dispose: () => {
        stop();
        localServer.stopUnless();
        publishingVersion++;
      },
    },
    vscode.workspace.onDidChangeConfiguration((event) => {
      if (
        event.affectsConfiguration("roslens.serverUrl") ||
        event.affectsConfiguration("roslens.autoStart")
      )
        void connect(false);
      if (event.affectsConfiguration("roslens.lensExecutable")) invalidate();
      if (event.affectsConfiguration("roslens.codeLens")) lensChanged.fire();
    }),
    vscode.workspace.onDidChangeWorkspaceFolders(() => invalidate()),
    vscode.workspace.onDidSaveTextDocument((document) => {
      if (
        !/(?:\/CMakeLists\.txt|\.(py|cpp|cxx|cc|c|h|hpp|xml|yaml|yml))$/.test(
          document.uri.path,
        )
      )
        return;
      const folder = vscode.workspace.getWorkspaceFolder(document.uri);
      if (folder) invalidate(folder);
    }),
    vscode.window.registerTerminalLinkProvider({
      provideTerminalLinks({ line }, cancellation) {
        const source = observation?.snapshot?.source_id;
        if (!source || cancellation.isCancellationRequested) return [];
        return terminalEvidenceLinks(observation?.findings ?? [], line).map(
          (item) => ({
            ...item,
            source,
            tooltip: "Explain observed finding with KBeacon",
          }),
        );
      },
      handleTerminalLink(link) {
        if (link.source === observation?.snapshot?.source_id)
          return explainSelection(link.text);
      },
    } satisfies vscode.TerminalLinkProvider<ExplanationLink>),
    vscode.languages.registerCodeLensProvider(selectDocuments, {
      onDidChangeCodeLenses: lensChanged.event,
      async provideCodeLenses(document, token) {
        if (!config().get("codeLens", true) || document.isDirty) return [];
        const folder = vscode.workspace.getWorkspaceFolder(document.uri);
        if (!folder) return [];
        const file = path
          .relative(folder.uri.fsPath, document.uri.fsPath)
          .split(path.sep)
          .join("/");
        const loaded = await indexed(folder);
        if (!loaded || token.isCancellationRequested || document.isDirty)
          return [];
        const { snapshot, fresh } = current();
        return loaded.graph.entities
          .filter(
            (entity) =>
              entity.file === file &&
              entity.line <= document.lineCount &&
              lensKinds.has(entity.kind),
          )
          .map((entity) => {
            const at = new vscode.Position(entity.line - 1, 0);
            const target = launchLensEntity(entity, loaded.graph, snapshot);
            const title = lensText(target, snapshot, fresh);
            return new vscode.CodeLens(
              new vscode.Range(at, at),
              title.includes(" | Inspect")
                ? {
                    ...localCommand("inspect", target.name, target.kind),
                    title,
                  }
                : { title, command: "" },
            );
          });
      },
    }),
    vscode.languages.registerHoverProvider(selectDocuments, {
      provideHover(document, at) {
        const name = selectedTopic(document, at);
        if (!name) return;
        const { snapshot, fresh } = current();
        const evidence = snapshot && topicEvidence(snapshot, name);
        if (!evidence) return;
        const text = new vscode.MarkdownString(undefined, false);
        text.appendText(`${name} · ${fresh ? "Observed" : "Stale snapshot"}`);
        if (evidence.types.length)
          text.appendText(`\n${evidence.types.join(", ")}`);
        text.appendText(
          `\n${evidence.topic?.rate == null ? "Rate unavailable" : `${evidence.topic.rate.toFixed(1)} Hz`} · ${evidence.pubs.length} pub · ${evidence.subs.length} sub`,
        );
        const policies = reliability([...evidence.pubs, ...evidence.subs]);
        if (policies) text.appendText(`\nReliability ${policies}`);
        for (const finding of observation?.findings.filter((item) =>
          item.entities.includes(name),
        ) ?? [])
          text.appendText(`\n${finding.rule_id} · ${finding.title}`);
        return new vscode.Hover(text);
      },
    }),
    vscode.languages.registerReferenceProvider(selectDocuments, {
      async provideReferences(document, at, _context, token) {
        return references(document, at, token);
      },
    }),
  );
  repaint();
  void connect(false);
}
