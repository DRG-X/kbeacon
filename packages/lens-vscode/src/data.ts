import { execFile } from "node:child_process";
import path from "node:path";
import type { components } from "../../web/src/generated/api.js" with {
  "resolution-mode": "import",
};
import type { CopilotResult } from "../../web/src/copilot-contract.js" with {
  "resolution-mode": "import",
};

type Schemas = components["schemas"];
type Topic = Pick<Schemas["Topic"], "name" | "types"> & { rate: number | null };
type Endpoint = Pick<Schemas["Endpoint"], "gid" | "kind" | "topic" | "type"> & {
  reliability?: string;
};
export type Entity = {
  file: string;
  line: number;
  col: number;
  kind: string;
  name: string | null;
  expression: string;
  dynamic: boolean;
};
type Finding = Pick<
  Schemas["Finding"],
  "id" | "title" | "severity" | "summary" | "rule_id" | "entities"
> & { refs: Anchor[]; fixTitles: string[] };
export type Anchor = Pick<Schemas["CodeRef"], "file" | "line" | "col">;
type Node = Pick<Schemas["Node"], "fqn"> & { endpoints: Endpoint[] };
export type Snapshot = Pick<Schemas["Snapshot"], "source_id" | "ts"> & {
  topics: Topic[];
  nodes: Node[];
  services: Array<Pick<Schemas["Service"], "name" | "types">>;
  actions: Array<Pick<Schemas["Action"], "name" | "types">>;
};
export type WorkspaceIssue = { path: string; code: string; detail: string };
export type WorkspaceDiagnostic = Anchor &
  WorkspaceIssue & {
    manifest: string;
    fixable: boolean;
    severity: "error" | "warning" | "info";
  };
export type Scan = {
  packages: Array<{ name: string; manifest: string }>;
  issues: WorkspaceIssue[];
};
type LaunchTopic = {
  nodeName: string;
  runtimeFqn: string;
  topic: string;
  messageType: string;
};
type LensEntity = Entity & { launch?: LaunchTopic };
export type Graph = {
  entities: Entity[];
  issues: WorkspaceIssue[];
  launchTopics: Map<string, LaunchTopic>;
};
export type Live = { snapshot: Snapshot | null; findings: Finding[] };
type BagTopic = Pick<
  Schemas["BagTopicSummary"],
  "name" | "type" | "count" | "rate_hz"
>;
type Bag = Pick<
  Schemas["BagOverview"],
  "id" | "label" | "storage" | "duration_s"
> & {
  topics: BagTopic[];
  issues: string[];
};

function object(value: unknown): Record<string, unknown> | undefined {
  return value !== null && typeof value === "object" && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : undefined;
}

function rows<T>(value: unknown, parse: (item: unknown) => T | undefined): T[] {
  const result: T[] = [];
  if (Array.isArray(value)) {
    for (const item of value) {
      const parsed = parse(item);
      if (parsed !== undefined) result.push(parsed);
    }
  }
  return result;
}

function strings(value: unknown): string[] {
  return rows(value, (item) => (typeof item === "string" ? item : undefined));
}

function parseCopilot(value: unknown, source: string): CopilotResult {
  const row = object(value);
  if (
    row?.mode !== "local" ||
    row.source !== source ||
    typeof row.answer !== "string"
  )
    throw new Error("Unsupported local Copilot response");
  return {
    answer: row.answer,
    references: rows(row.references, (item) => {
      const ref = object(item);
      if (
        typeof ref?.id === "string" &&
        typeof ref.title === "string" &&
        typeof ref.attribution === "string" &&
        typeof ref.excerpt === "string" &&
        typeof ref.url === "string" &&
        ref.url.startsWith("https://docs.ros.org/en/")
      )
        return {
          id: ref.id,
          title: ref.title,
          attribution: ref.attribution,
          excerpt: ref.excerpt,
          url: ref.url,
        };
    }).slice(0, 3),
    sections: rows(row.sections, (item) => {
      const entry = object(item);
      if (
        typeof entry?.finding_id === "string" &&
        typeof entry.rule_id === "string" &&
        typeof entry.title === "string" &&
        typeof entry.summary === "string"
      )
        return {
          finding_id: entry.finding_id,
          rule_id: entry.rule_id,
          title: entry.title,
          summary: entry.summary,
        };
    }),
    evidence: rows(row.evidence, (item) => {
      const entry = object(item);
      const kind = entry?.kind;
      if (
        typeof entry?.id === "string" &&
        (kind === "table" ||
          kind === "series" ||
          kind === "text" ||
          kind === "log" ||
          kind === "bag_range")
      )
        return { id: entry.id, kind };
    }),
    suggested_fixes: rows(row.suggested_fixes, (item) => {
      const entry = object(item);
      if (typeof entry?.id === "string" && typeof entry.title === "string")
        return { id: entry.id, title: entry.title };
    }),
    unknowns: strings(row.unknowns),
  };
}

export function workspacePath(value: unknown): string | undefined {
  if (
    typeof value !== "string" ||
    !value ||
    /[\\:\u0000]/.test(value) ||
    path.posix.isAbsolute(value)
  )
    return;
  if (
    value
      .split("/")
      .some(
        (component) => component === ".." || component === "." || !component,
      )
  )
    return;
  return value;
}

function anchor(value: unknown): Anchor | undefined {
  const row = object(value);
  const file = workspacePath(row?.file);
  if (
    !file ||
    typeof row?.line !== "number" ||
    typeof row.col !== "number" ||
    !Number.isSafeInteger(row.line) ||
    !Number.isSafeInteger(row.col) ||
    row.line < 1 ||
    row.col < 1
  )
    return;
  return { file, line: row.line, col: row.col };
}

function issue(value: unknown): WorkspaceIssue | undefined {
  const row = object(value);
  const file = workspacePath(row?.path);
  if (!file || typeof row?.code !== "string" || typeof row.detail !== "string")
    return;
  return { path: file, code: row.code, detail: row.detail };
}

function anchorKey({ file, line, col }: Anchor): string {
  return JSON.stringify([file, line, col]);
}

export function parseGraph(value: unknown): Graph {
  const result = object(value);
  if (
    !result ||
    !Array.isArray(result.entities) ||
    !Array.isArray(result.issues)
  )
    throw new Error("Unsupported workspace graph response");
  const launchTopics = new Map<string, LaunchTopic>();
  const seen = new Set<string>();
  for (const binding of rows(result.launch_topics, (value) => {
    const row = object(value);
    const ref = anchor(row);
    if (
      !ref ||
      typeof row?.node_name !== "string" ||
      !(
        absoluteTopic(row.node_name) ||
        /^[A-Za-z_][A-Za-z0-9_]*$/.test(row.node_name)
      ) ||
      typeof row?.runtime_fqn !== "string" ||
      !absoluteTopic(row.runtime_fqn) ||
      typeof row.topic !== "string" ||
      !absoluteTopic(row.topic) ||
      typeof row.message_type !== "string" ||
      !/^[A-Za-z][A-Za-z0-9_]*\/msg\/[A-Za-z][A-Za-z0-9_]*$/.test(
        row.message_type,
      )
    )
      return;
    return {
      key: anchorKey(ref),
      evidence: {
        nodeName: row.node_name,
        runtimeFqn: row.runtime_fqn,
        topic: row.topic,
        messageType: row.message_type,
      },
    };
  })) {
    if (seen.has(binding.key)) {
      launchTopics.delete(binding.key);
    } else {
      seen.add(binding.key);
      launchTopics.set(binding.key, binding.evidence);
    }
  }
  return {
    entities: rows(result.entities, (value) => {
      const row = object(value);
      const ref = anchor(row);
      if (
        !ref ||
        typeof row?.kind !== "string" ||
        typeof row.name_expr !== "string" ||
        typeof row.dynamic !== "boolean"
      )
        return;
      return {
        ...ref,
        kind: row.kind,
        name: typeof row.resolved_name === "string" ? row.resolved_name : null,
        expression: row.name_expr,
        dynamic: row.dynamic,
      };
    }),
    issues: rows(result.issues, issue),
    launchTopics,
  };
}

export function parseScan(value: unknown): Scan {
  const result = object(value);
  if (
    !result ||
    !Array.isArray(result.packages) ||
    !Array.isArray(result.issues)
  )
    throw new Error("Unsupported workspace scan response");
  return {
    packages: rows(result.packages, (item) => {
      const row = object(item);
      const manifest = workspacePath(row?.manifest_path);
      if (!manifest || typeof row?.name !== "string") return;
      return { name: row.name, manifest };
    }),
    issues: rows(result.issues, issue),
  };
}

export function parseWorkspaceDiagnostics(
  value: unknown,
): WorkspaceDiagnostic[] {
  return rows(object(value)?.diagnostics, (value) => {
    const row = object(value);
    const diagnostic = issue(row);
    if (
      !diagnostic ||
      !/^(?:DEP-(?:00[12346789]|01[01])|CONC-00[1-5])$/.test(diagnostic.code)
    )
      return;
    const ref = anchor({
      file: diagnostic.path,
      line: row?.line,
      col: row?.col,
    });
    const manifest = workspacePath(row?.manifest_path);
    if (ref && manifest)
      return {
        ...diagnostic,
        ...ref,
        manifest,
        fixable:
          ["DEP-004", "DEP-006"].includes(diagnostic.code) &&
          Array.isArray(row?.repair) &&
          row.repair.length > 0,
        severity:
          row?.severity === "warning" || row?.severity === "info"
            ? row.severity
            : "error",
      };
  });
}

function namedTypes(
  value: unknown,
): { name: string; types: string[] } | undefined {
  const row = object(value);
  if (typeof row?.name !== "string" || !Array.isArray(row.types)) return;
  return { name: row.name, types: strings(row.types) };
}

export function parseSnapshot(value: unknown): Snapshot {
  const snapshot = object(value);
  if (
    snapshot?.schema_version !== 1 ||
    typeof snapshot.source_id !== "string" ||
    typeof snapshot.ts !== "string" ||
    !Number.isFinite(Date.parse(snapshot.ts))
  )
    throw new Error("Unsupported snapshot response");
  for (const field of ["topics", "nodes", "services", "actions"]) {
    if (snapshot[field] !== undefined && !Array.isArray(snapshot[field]))
      throw new Error("Unsupported snapshot response");
  }
  return {
    ts: snapshot.ts,
    source_id: snapshot.source_id,
    topics: rows(snapshot.topics, (value) => {
      const topic = namedTypes(value);
      if (!topic) return;
      const rate = object(object(value)?.stats)?.hz_avg;
      return {
        ...topic,
        rate:
          typeof rate === "number" && Number.isFinite(rate) && rate >= 0
            ? rate
            : null,
      };
    }),
    nodes: rows(snapshot.nodes, (value) => {
      const node = object(value);
      if (typeof node?.fqn !== "string") return;
      return {
        fqn: node.fqn,
        endpoints: rows(node.endpoints, (value) => {
          const item = object(value);
          if (
            typeof item?.gid !== "string" ||
            typeof item.topic !== "string" ||
            typeof item.type !== "string" ||
            (item.kind !== "pub" && item.kind !== "sub")
          )
            return;
          const reliability = object(item.qos)?.reliability;
          return {
            gid: item.gid,
            topic: item.topic,
            type: item.type,
            kind: item.kind,
            reliability:
              typeof reliability === "string" ? reliability : undefined,
          };
        }),
      };
    }),
    services: rows(snapshot.services, namedTypes),
    actions: rows(snapshot.actions, namedTypes),
  };
}

export function parseFindings(value: unknown): Finding[] {
  if (!Array.isArray(value)) throw new Error("Unsupported findings response");
  return rows(value, (item) => {
    const row = object(item);
    const severity = row?.severity;
    if (
      !row ||
      typeof row.id !== "string" ||
      typeof row.title !== "string" ||
      typeof row.summary !== "string" ||
      typeof row.rule_id !== "string" ||
      (severity !== "critical" &&
        severity !== "error" &&
        severity !== "warning" &&
        severity !== "info")
    )
      return;
    if (row.status !== "open" && row.status !== "ack") return;
    return {
      id: row.id,
      rule_id: row.rule_id,
      title: row.title,
      summary: row.summary,
      severity,
      entities: strings(row.entities),
      refs: rows(row.code_refs, anchor),
      fixTitles: rows(row.fixes, (fix) => {
        const title = object(fix)?.title;
        return typeof title === "string" && title.length ? title : undefined;
      }).slice(0, 10),
    };
  });
}

function parseBags(value: unknown): Bag[] {
  if (!Array.isArray(value)) throw new Error("Unsupported recordings response");
  return rows(value, (entry) => {
    const row = object(entry);
    if (
      typeof row?.id !== "string" ||
      !/^[a-f0-9]{64}$/.test(row.id) ||
      typeof row.label !== "string" ||
      !row.label ||
      (row.storage !== "mcap" && row.storage !== "sqlite3") ||
      typeof row.duration_s !== "number" ||
      !Number.isFinite(row.duration_s) ||
      row.duration_s < 0 ||
      !Array.isArray(row.topics) ||
      !Array.isArray(row.issues)
    )
      return;
    return {
      id: row.id,
      label: row.label,
      storage: row.storage,
      duration_s: row.duration_s,
      issues: strings(row.issues),
      topics: rows(row.topics, (entry) => {
        const topic = object(entry);
        if (
          typeof topic?.name !== "string" ||
          typeof topic.type !== "string" ||
          typeof topic.count !== "number" ||
          !Number.isSafeInteger(topic.count) ||
          topic.count < 0
        )
          return;
        const rate = topic.rate_hz;
        return {
          name: topic.name,
          type: topic.type,
          count: topic.count,
          rate_hz:
            typeof rate === "number" && Number.isFinite(rate) && rate >= 0
              ? rate
              : null,
        };
      }),
    };
  });
}

export function serverOrigin(value: string): URL {
  const url = new URL(value);
  const literalLoopback =
    /^http:\/\/(127\.0\.0\.1|\[::1\]|localhost)(:\d+)?\/?$/i.test(value);
  if (
    (url.protocol !== "https:" && !literalLoopback) ||
    url.username ||
    url.password ||
    url.pathname !== "/" ||
    url.search ||
    url.hash
  ) {
    throw new Error("Use a loopback HTTP origin or a remote HTTPS origin");
  }
  return url;
}

const MAX_RESPONSE = 8 * 1024 * 1024;

type Route =
  "/api/v1/graph" | "/api/v1/findings" | "/api/v1/doctor/run" | "/api/v1/bags";
const localCopilotRoute = "/api/v1/ai/answer";
type Transport = typeof fetch;
export class Api {
  constructor(
    readonly origin: URL,
    private readonly token?: string,
    private readonly transport: Transport = fetch,
  ) {}

  async request(route: Route, source?: string): Promise<unknown> {
    return this.readJson(route, source);
  }

  private async readJson(
    route: Route | typeof localCopilotRoute,
    source?: string,
    body?: Schemas["CopilotRequest"],
  ): Promise<unknown> {
    const url = new URL(route, this.origin);
    if (source) url.searchParams.set("source", source);
    const headers = new Headers();
    if (this.token) headers.set("Authorization", `Bearer ${this.token}`);
    if (body) headers.set("Content-Type", "application/json");
    const response = await this.transport(url, {
      method: body || route === "/api/v1/doctor/run" ? "POST" : "GET",
      headers,
      body: body ? JSON.stringify(body) : undefined,
      redirect: "error",
      signal: AbortSignal.timeout(5000),
    });
    if (response.status === (route === "/api/v1/bags" ? 404 : 503)) {
      await response.body?.cancel();
      return null;
    }
    if (!response.ok || !response.body) {
      await response.body?.cancel();
      throw new Error(`Lens server returned HTTP ${response.status}`);
    }
    const reader = response.body.getReader();
    const decoder = new TextDecoder("utf-8", { fatal: true });
    const chunks: string[] = [];
    let bytes = 0;
    try {
      while (true) {
        const chunk = await reader.read();
        if (chunk.done) break;
        bytes += chunk.value.byteLength;
        if (bytes > MAX_RESPONSE)
          throw new Error("Lens response exceeds the supported size");
        chunks.push(decoder.decode(chunk.value, { stream: true }));
      }
      chunks.push(decoder.decode());
      return JSON.parse(chunks.join("")) as unknown;
    } catch (error) {
      await reader.cancel().catch(() => undefined);
      throw error;
    } finally {
      reader.releaseLock();
    }
  }

  async live(): Promise<Live> {
    const raw = await this.request("/api/v1/graph");
    if (raw === null) return { snapshot: null, findings: [] };
    const snapshot = parseSnapshot(raw);
    const findings = await this.request("/api/v1/findings", snapshot.source_id);
    return {
      snapshot,
      findings: findings === null ? [] : parseFindings(findings),
    };
  }

  async bags(): Promise<Bag[] | null> {
    const raw = await this.request("/api/v1/bags");
    return raw === null ? null : parseBags(raw);
  }

  async askCopilot(source: string, question: string): Promise<CopilotResult> {
    const answer = await this.readJson(localCopilotRoute, undefined, {
      source,
      question,
      mode: "ask",
      local_only: true,
      workspace_notes: false,
    });
    return parseCopilot(answer, source);
  }
}

export async function scanWorkspace(
  executable: string,
  worktree: string,
  command: "graph" | "scan" | "diagnose",
): Promise<unknown> {
  return workspaceCommand(executable, worktree, [
    "workspace",
    command,
    worktree,
  ]);
}

async function workspaceCommand(
  executable: string,
  worktree: string,
  args: string[],
): Promise<unknown> {
  const stdout = await workspaceOutput(executable, worktree, args);
  try {
    return JSON.parse(stdout) as unknown;
  } catch {
    throw new Error("Lens workspace command did not return JSON");
  }
}

async function workspaceOutput(
  executable: string,
  worktree: string,
  args: string[],
): Promise<string> {
  if (
    (!path.isAbsolute(executable) && !/^[\w.-]+$/.test(executable)) ||
    !path.isAbsolute(worktree)
  ) {
    throw new Error(
      "Set the Lens executable to a name on PATH or an absolute path",
    );
  }
  return new Promise((resolve, reject) => {
    execFile(
      executable,
      args,
      {
        shell: false,
        timeout: 15000,
        maxBuffer: MAX_RESPONSE,
        windowsHide: true,
      },
      (error, stdout) => {
        if (error) {
          reject(
            new Error(
              "Lens workspace command failed; check the executable and workspace extras",
            ),
          );
          return;
        }
        resolve(stdout);
      },
    );
  });
}

export async function previewGeneration(
  executable: string,
  worktree: string,
  input:
    { template: "node_py" | "node_cpp"; name: string } | { prompt: string },
): Promise<string> {
  const options = ["--workspace", worktree, "--json"];
  const args =
    "prompt" in input
      ? ["generate", ...options, "--", input.prompt]
      : ["scaffold", ...options, "--", input.template, input.name];
  const result = object(await workspaceCommand(executable, worktree, args));
  if (
    typeof result?.digest !== "string" ||
    !/^[0-9a-f]{64}$/.test(result.digest) ||
    typeof result.diff !== "string" ||
    !result.diff
  )
    throw new Error("Lens returned an invalid generation preview");
  return `${result.diff}\nReview digest ${result.digest}\n`;
}

export async function previewMigration(
  executable: string,
  worktree: string,
  source: "humble" | "jazzy",
  target: "jazzy" | "lyrical",
): Promise<string> {
  const report = await workspaceOutput(executable, worktree, [
    "migrate",
    worktree,
    `--from=${source}`,
    `--to=${target}`,
  ]);
  if (
    !report.startsWith(`# ROS 2 migration preview · ${source} to ${target}\n`)
  )
    throw new Error("Lens returned an invalid migration preview");
  return report;
}

export async function previewDependencyFix(
  executable: string,
  worktree: string,
  finding: WorkspaceDiagnostic,
): Promise<{ digest: string; diff: string }> {
  const result = object(await dependencyFix(executable, worktree, finding));
  if (
    typeof result?.digest !== "string" ||
    !/^[0-9a-f]{64}$/.test(result.digest) ||
    typeof result.diff !== "string" ||
    !result.diff ||
    !Array.isArray(result.files) ||
    result.files.length !== 1 ||
    object(result.files[0])?.path !== finding.manifest
  )
    throw new Error("Lens returned an invalid dependency patch preview");
  return { digest: result.digest, diff: result.diff };
}

export async function applyDependencyFix(
  executable: string,
  worktree: string,
  finding: WorkspaceDiagnostic,
  digest: string,
): Promise<string> {
  const result = object(
    await dependencyFix(executable, worktree, finding, digest),
  );
  if (
    result?.digest !== digest ||
    typeof result.undo_token !== "string" ||
    !/^[0-9a-f]{32}$/.test(result.undo_token)
  )
    throw new Error("Lens did not return a matching dependency patch receipt");
  return result.undo_token;
}

function dependencyFix(
  executable: string,
  worktree: string,
  finding: WorkspaceDiagnostic,
  digest?: string,
): Promise<unknown> {
  const args = [
    "workspace",
    "fix",
    worktree,
    `--diagnostic-code=${finding.code}`,
    `--diagnostic-file=${finding.file}`,
    `--line=${finding.line}`,
    `--column=${finding.col}`,
  ];
  if (digest !== undefined) args.push(`--approve=${digest}`);
  return workspaceCommand(executable, worktree, args);
}

export async function undoDependencyFix(
  executable: string,
  worktree: string,
  token: string,
): Promise<void> {
  if (!/^[0-9a-f]{32}$/.test(token))
    throw new Error("Lens undo token is invalid");
  const result = object(
    await workspaceCommand(executable, worktree, [
      "patch",
      "undo",
      worktree,
      token,
      "--json",
    ]),
  );
  if (result?.status !== "restored")
    throw new Error("Lens did not confirm the undo");
}

export function isFresh(
  snapshot: Snapshot,
  period: number,
  now = Date.now(),
): boolean {
  const delta = now - Date.parse(snapshot.ts);
  return delta >= -5000 && delta <= Math.max(15000, period * 3);
}

const topicKinds = new Set(["publisher", "subscriber"]);
export const lensKinds = new Set([
  "publisher",
  "subscriber",
  "service",
  "client",
  "action_server",
  "action_client",
  "timer",
]);

export function absoluteTopic(value: string): boolean {
  return /^\/(?:[A-Za-z_][A-Za-z0-9_]*\/)*[A-Za-z_][A-Za-z0-9_]*$/.test(value);
}

export function launchLensEntity(
  entity: Entity,
  graph: Graph,
  snapshot: Snapshot | null,
): LensEntity {
  if (entity.dynamic || !topicKinds.has(entity.kind) || !snapshot)
    return entity;
  const launch = graph.launchTopics.get(anchorKey(entity));
  if (!launch) return entity;
  const matches = snapshot.nodes.filter(({ fqn }) => fqn === launch.runtimeFqn);
  if (matches.length !== 1) return entity;
  const competing = snapshot.nodes.some(
    ({ fqn }) =>
      fqn !== launch.runtimeFqn &&
      (launch.nodeName.startsWith("/")
        ? fqn === launch.nodeName
        : fqn.slice(fqn.lastIndexOf("/") + 1) === launch.nodeName),
  );
  if (competing) return entity;
  return { ...entity, name: launch.topic, launch };
}

export function utf16Column(text: string, oneBasedByteColumn: number): number {
  return Buffer.from(text, "utf8")
    .subarray(0, oneBasedByteColumn - 1)
    .toString("utf8").length;
}

export function topicEvidence(snapshot: Snapshot, name: string) {
  const topic = snapshot.topics.find((item) => item.name === name);
  const endpoints = new Map<string, Endpoint>();
  for (const node of snapshot.nodes) {
    for (const item of node.endpoints) {
      if (item.topic === name)
        endpoints.set(`${node.fqn}:${item.kind}:${item.gid}`, item);
    }
  }
  if (!topic && endpoints.size === 0) return;
  const observed = Array.from(endpoints.values());
  const pubs = observed.filter((item) => item.kind === "pub");
  const subs = observed.filter((item) => item.kind === "sub");
  const types = Array.from(
    new Set([...(topic?.types ?? []), ...observed.map((item) => item.type)]),
  ).sort();
  return { topic, pubs, subs, types };
}

export function reliability(endpoints: Endpoint[]): string | undefined {
  const policies = Array.from(
    new Set(
      endpoints.map((item) => item.reliability?.toUpperCase() ?? "UNKNOWN"),
    ),
  ).sort();
  return policies.length ? policies.join(" / ") : undefined;
}

export function lensText(
  entity: LensEntity,
  snapshot: Snapshot | null,
  fresh: boolean,
): string {
  if (entity.kind === "timer") return "Timer metrics unavailable";
  if (entity.dynamic || !entity.name || !absoluteTopic(entity.name))
    return "Runtime name unresolved";
  if (!snapshot) return "No ROS observation";
  if (!fresh) return "ROS observation stale";
  if (topicKinds.has(entity.kind)) {
    const evidence = topicEvidence(snapshot, entity.name);
    if (!evidence) return "Not observed";
    const kind = entity.kind === "publisher" ? "pub" : "sub";
    const launch = entity.launch;
    const endpoints = launch
      ? (snapshot.nodes
          .find(({ fqn }) => fqn === launch.runtimeFqn)
          ?.endpoints.filter(
            (endpoint) =>
              endpoint.kind === kind &&
              endpoint.topic === launch.topic &&
              endpoint.type === launch.messageType,
          ) ?? [])
      : kind === "pub"
        ? evidence.pubs
        : evidence.subs;
    if (!endpoints.length) return "No matching endpoint observed";
    const rate = evidence.topic?.rate;
    return [
      rate == null ? "Rate unavailable" : `${rate.toFixed(1)} Hz`,
      `${evidence.pubs.length} pub · ${evidence.subs.length} sub`,
      reliability(endpoints),
      "Inspect topic",
    ]
      .filter(Boolean)
      .join(" | ");
  }
  const service = entity.kind === "service" || entity.kind === "client";
  const item = (service ? snapshot.services : snapshot.actions).find(
    (item) => item.name === entity.name,
  );
  return item
    ? `${service ? "Service" : "Action"} observed | Inspect`
    : "Not observed";
}

export function topicReferences(graph: Graph, name: string): Entity[] {
  if (!absoluteTopic(name)) return [];
  return graph.entities.filter(
    (item) => topicKinds.has(item.kind) && !item.dynamic && item.name === name,
  );
}

export function findingsInSelection(
  findings: Live["findings"],
  text: string,
): Live["findings"] {
  const tokens = new Set(text.slice(0, 4096).match(/[A-Za-z0-9_/-]+/g) ?? []);
  return findings.filter(
    (finding) =>
      tokens.has(finding.rule_id) ||
      finding.entities.some(
        (entity) => absoluteTopic(entity) && tokens.has(entity),
      ),
  );
}

export function terminalEvidenceLinks(
  findings: Live["findings"],
  line: string,
) {
  const known = new Set(
    findings.flatMap((finding) => [
      finding.rule_id,
      ...finding.entities.filter(absoluteTopic),
    ]),
  );
  const links = [];
  for (const match of line.slice(0, 4096).matchAll(/[A-Za-z0-9_/-]+/g)) {
    if (!known.has(match[0])) continue;
    links.push({
      text: match[0],
      startIndex: match.index,
      length: match[0].length,
    });
    if (links.length === 16) break;
  }
  return links;
}
