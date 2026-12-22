import { ProviderSettings } from "./credentials";
import { useMemo, useState } from "react";
import { useMutation, useQuery } from "@tanstack/react-query";
import {
  Activity,
  ArrowRight,
  CircleCheck,
  Network,
  Pause,
  Play,
  Router,
  TriangleAlert,
} from "lucide-react";

import {
  api,
  displayAge,
  displayBandwidth,
  displayNumber,
  displayTime,
  FINDING_STATUS_LABELS,
  formatTypeName,
  logKey,
  matchesSearch,
  readApi,
  sourceParams,
  topicEndpoints,
  type Finding,
  type Frame,
  type HealthReport,
  type LogEntry,
  type RosNode,
  type Snapshot,
} from "./data";
import "./frames.css";
import { DiagnosticsPanel } from "./diagnostics";
import { LocalDiagnosticsSettings } from "./onboarding";
import { DataTable, Details, Empty, SearchField, Severity } from "./ui";

export type Entity = {
  kind: "node" | "topic" | "frame" | "finding" | "log";
  id: string;
};
export type SelectEntity = (entity: Entity) => void;

const EMPTY_LOGS: readonly LogEntry[] = [];
const LEVELS = ["debug", "info", "warning", "error", "fatal", "unknown"];

export function Overview({
  snapshot,
  findings,
  logs,
  report,
  onSelect,
  onOpenGraph,
  onOpenFindings,
}: {
  snapshot: Snapshot;
  findings: readonly Finding[];
  logs: readonly LogEntry[];
  report: HealthReport | undefined;
  onSelect: SelectEntity;
  onOpenGraph: () => void;
  onOpenFindings: (category?: string) => void;
}) {
  const nodes = snapshot.nodes ?? [];
  const topics = snapshot.topics ?? [];
  const frames = snapshot.tf?.frames ?? [];
  const errors = findings.filter(
    ({ severity }) => severity === "error" || severity === "critical",
  );
  const warnings = findings.filter(({ severity }) => severity === "warning");
  const recent = logs
    .filter(({ level }) => ["error", "fatal", "warning"].includes(level))
    .slice(0, 4);
  const endpoints = useMemo(() => topicEndpoints(nodes), [nodes]);
  const connections = [...endpoints.entries()]
    .filter(([name]) => name !== "/rosout" && name !== "/parameter_events")
    .slice(0, 4);

  return (
    <div className="overview">
      <div className="stats" aria-label="Snapshot metrics">
        <div className="stat">
          <span className="stat-name">
            <Activity aria-hidden="true" /> Health
          </span>
          <strong>
            {report ? displayNumber(report.score) : "—"}
            <small>{report ? " / 100" : ""}</small>
          </strong>
          <span>
            {report
              ? `Checked at ${displayTime(report.ts)}`
              : "Run Doctor for a score"}
          </span>
        </div>
        <div className="stat">
          <span className="stat-name">
            <Network aria-hidden="true" /> Nodes
          </span>
          <strong>{displayNumber(nodes.length)}</strong>
          <span>
            {displayNumber(new Set(nodes.map((node) => node.namespace)).size)}{" "}
            namespaces
          </span>
        </div>
        <div className="stat">
          <span className="stat-name">
            <Router aria-hidden="true" /> Topics
          </span>
          <strong>{displayNumber(topics.length)}</strong>
          <span>
            {topics.filter((topic) => topic.stats != null).length} sampled
          </span>
        </div>
        <div className="stat">
          <span className="stat-name">
            <TriangleAlert aria-hidden="true" /> Findings
          </span>
          <strong>{displayNumber(findings.length)}</strong>
          <span>
            {errors.length} errors · {warnings.length} warnings
          </span>
        </div>
      </div>
      {report && Object.keys(report.categories).length > 0 && (
        <section className="panel categories" aria-label="Health by category">
          {Object.entries(report.categories).map(([category, score]) => (
            <button
              key={category}
              type="button"
              onClick={() => onOpenFindings(category)}
            >
              <span>{formatTypeName(category)}</span>
              <strong>{displayNumber(score)}</strong>
            </button>
          ))}
        </section>
      )}
      <div className="overview-grid">
        <section className="panel">
          <header className="panel-heading">
            <h2>Top findings</h2>
            <button
              className="text-button"
              onClick={() => onOpenFindings()}
              type="button"
            >
              Findings <ArrowRight size={15} aria-hidden="true" />
            </button>
          </header>
          {findings.length ? (
            <ul className="compact-list">
              {findings.slice(0, 5).map((finding) => (
                <li key={finding.id}>
                  <button
                    className="compact-action"
                    type="button"
                    onClick={() =>
                      onSelect({ kind: "finding", id: finding.id })
                    }
                  >
                    <Severity severity={finding.severity} />
                    <span>
                      <strong>{finding.title}</strong>
                      <small>{finding.rule_id}</small>
                    </span>
                    <ArrowRight
                      size={16}
                      className="trailing"
                      aria-hidden="true"
                    />
                  </button>
                </li>
              ))}
            </ul>
          ) : (
            <Empty title="No active findings">
              The latest report contains no active findings.
            </Empty>
          )}
        </section>
        <section className="panel">
          <header className="panel-heading">
            <h2>Live vitals</h2>
          </header>
          <Details
            values={[
              ["TF frames", displayNumber(frames.length)],
              ["Services", displayNumber(snapshot.services?.length ?? 0)],
              ["Actions", displayNumber(snapshot.actions?.length ?? 0)],
              ["Host CPU", displayNumber(snapshot.host?.cpu_percent, "%")],
              [
                "Host memory",
                snapshot.host?.memory_bytes == null
                  ? "—"
                  : displayNumber(
                      snapshot.host.memory_bytes / 1024 ** 2,
                      " MiB",
                    ),
              ],
              [
                "Observer bandwidth",
                displayBandwidth(snapshot.monitoring?.bandwidth_bytes_s),
              ],
            ]}
          />
        </section>
        <section className="panel">
          <header className="panel-heading">
            <h2>Graph at a glance</h2>
            <button className="text-button" onClick={onOpenGraph} type="button">
              Graph <ArrowRight size={15} aria-hidden="true" />
            </button>
          </header>
          {connections.length ? (
            <ul className="compact-list mini-graph">
              {connections.map(([name, links]) => (
                <li key={name}>
                  <span>
                    {links.filter((link) => link.kind === "pub").length} pub
                  </span>
                  <ArrowRight aria-hidden="true" size={13} />
                  <button
                    className="entity"
                    type="button"
                    onClick={() => onSelect({ kind: "topic", id: name })}
                  >
                    {name}
                  </button>
                  <ArrowRight aria-hidden="true" size={13} />
                  <span>
                    {links.filter((link) => link.kind === "sub").length} sub
                  </span>
                </li>
              ))}
            </ul>
          ) : (
            <Empty title="No topic edges">
              The captured graph contains no user-topic connections.
            </Empty>
          )}
        </section>
        <section className="panel">
          <header className="panel-heading">
            <h2>Recent log warnings</h2>
          </header>
          {recent.length ? (
            <ul className="compact-list">
              {recent.map((log, index) => (
                <li key={logKey(log) + index}>
                  <button
                    className="compact-action"
                    type="button"
                    onClick={() => onSelect({ kind: "log", id: logKey(log) })}
                  >
                    <Severity severity={log.level} />
                    <span>
                      <strong>{log.message}</strong>
                      <small>
                        {log.node} · {displayTime(log.ts)}
                      </small>
                    </span>
                  </button>
                </li>
              ))}
            </ul>
          ) : (
            <Empty title="No warning or error logs">
              The current capture has no recent warning or error messages.
            </Empty>
          )}
        </section>
      </div>
      <DiagnosticsPanel
        key={snapshot.source_id}
        statuses={snapshot.diagnostics}
      />
    </div>
  );
}

function RateTrend({ rates }: { rates: (number | null | undefined)[] }) {
  const measured = rates.filter((r): r is number => r != null);
  if (measured.length < 2) return null;
  const max = Math.max(...measured, 1);
  return (
    <svg
      className="rate-trend"
      viewBox="0 0 60 20"
      role="img"
      aria-label={`Recent Hz: ${rates.map((r) => (r == null ? "unsampled" : displayNumber(r))).join(", ")}`}
    >
      <path
        fill="none"
        stroke="currentColor"
        strokeWidth="2"
        d={rates
          .map((r, i) =>
            r == null
              ? ""
              : (rates[i - 1] == null ? "M" : "L") +
                (i * 58) / (rates.length - 1) +
                " " +
                (19 - (18 * r) / max),
          )
          .join(" ")}
      />
    </svg>
  );
}
export function TopicsView({
  history,
  snapshot,
  onSelect,
  selected,
}: {
  history: Snapshot[];
  snapshot: Snapshot;
  onSelect: SelectEntity;
  selected?: string | undefined;
}) {
  const [filter, setFilter] = useState("");
  const [order, setOrder] = useState("name");
  const endpoints = useMemo(
    () => topicEndpoints(snapshot.nodes ?? []),
    [snapshot.nodes],
  );
  const trend = useMemo(
    () =>
      history.map(
        (frame) => new Map(frame.topics?.map((t) => [t.name, t.stats?.hz_avg])),
      ),
    [history],
  );
  const pausedTopics = snapshot.monitoring?.demoted_topics;
  const rows = useMemo(() => {
    const topics = (snapshot.topics ?? [])
      .filter(({ name, types }) =>
        matchesSearch(name + " " + types.join(" "), filter),
      )
      .sort((a, b) =>
        order === "rate"
          ? (b.stats?.hz_avg ?? -1) - (a.stats?.hz_avg ?? -1)
          : order === "bandwidth"
            ? (b.stats?.bw_bytes_s ?? -1) - (a.stats?.bw_bytes_s ?? -1)
            : a.name.localeCompare(b.name),
      );
    const demoted = new Set(pausedTopics);
    return topics.map((topic) => ({
      id: topic.name,
      label: topic.name,
      cells: () => {
        const interfaces = endpoints.get(topic.name) ?? [];
        const publishers = interfaces.filter(
          (link) => link.kind === "pub",
        ).length;
        const types = topic.types.join(", ");
        return [
          <code title={types}>{types}</code>,
          `${publishers} / ${interfaces.length - publishers}`,
          <span className="topic-rate">
            {displayNumber(topic.stats?.hz_avg, " Hz")}
            <RateTrend rates={trend.map((frame) => frame.get(topic.name))} />
          </span>,
          topic.stats?.jitter_cv == null
            ? "—"
            : displayNumber(topic.stats.jitter_cv * 100, "%"),
          displayBandwidth(topic.stats?.bw_bytes_s),
          displayAge(topic.stats?.last_msg_age_ms),
          demoted.has(topic.name)
            ? "On demand · budget"
            : topic.stats
              ? formatTypeName(topic.stats.monitor_mode)
              : "unsampled",
        ];
      },
    }));
  }, [snapshot.topics, pausedTopics, endpoints, filter, order, trend]);
  return (
    <section className="panel">
      <div className="panel-toolbar">
        <SearchField
          label="Filter topics"
          value={filter}
          onChange={setFilter}
        />
        <label className="select-field">
          <span className="sr-only">Sort topics</span>
          <select
            value={order}
            onChange={(event) => setOrder(event.target.value)}
          >
            <option value="name">Sort by name</option>
            <option value="rate">Highest rate</option>
            <option value="bandwidth">Highest bandwidth</option>
          </select>
        </label>
        <span className="muted count">{rows.length} topics</span>
      </div>
      <div className="panel-note">
        Image and point-cloud payloads are only sampled on demand when enabled
        at the agent.
      </div>
      {rows.length ? (
        <DataTable
          label="Observed topics"
          columns={[
            "Topic",
            "Message type",
            "Pub / sub",
            "Rate",
            "Jitter",
            "Bandwidth",
            "Last message",
            "Monitoring",
          ]}
          rows={rows}
          onSelect={(id) => onSelect({ kind: "topic", id })}
          selected={selected}
        />
      ) : (
        <Empty title="No matching topics">
          The current filter returned no topics. Try another name or message
          type.
        </Empty>
      )}
    </section>
  );
}

export function NodesView({
  nodes,
  findings,
  onSelect,
  selected,
}: {
  nodes: readonly RosNode[];
  findings: readonly Finding[];
  onSelect: SelectEntity;
  selected?: string | undefined;
}) {
  const [filter, setFilter] = useState("");
  const matching = nodes.filter((node) => matchesSearch(node.fqn, filter));
  const findingCounts = new Map<string, number>();
  for (const finding of findings) {
    for (const entity of finding.entities)
      findingCounts.set(entity, (findingCounts.get(entity) ?? 0) + 1);
  }
  return (
    <section className="panel">
      <div className="panel-toolbar">
        <SearchField label="Filter nodes" value={filter} onChange={setFilter} />
        <span className="muted count">{matching.length} nodes</span>
      </div>
      {matching.length ? (
        <DataTable
          label="Observed nodes"
          columns={[
            "Node",
            "Lifecycle",
            "PID",
            "CPU",
            "Memory",
            "Pub / sub",
            "Findings",
          ]}
          rows={matching.map((node, index) => ({
            id: JSON.stringify([node.fqn, index]),
            label: node.fqn,
            cells: [
              node.lifecycle_state ?? "—",
              node.pid ?? "—",
              displayNumber(node.cpu_percent, "%"),
              node.memory_bytes == null
                ? "—"
                : displayNumber(node.memory_bytes / 1024 ** 2, " MiB"),
              (node.endpoints ?? []).filter(({ kind }) => kind === "pub")
                .length +
                " / " +
                (node.endpoints ?? []).filter(({ kind }) => kind === "sub")
                  .length,
              findingCounts.get(node.fqn) ?? 0,
            ],
          }))}
          onSelect={(id) =>
            onSelect({ kind: "node", id: JSON.parse(id)[0] as string })
          }
          selected={
            selected === undefined
              ? undefined
              : JSON.stringify([
                  selected,
                  matching.findIndex((node) => node.fqn === selected),
                ])
          }
        />
      ) : (
        <Empty title="No matching nodes">
          Clear the filter or check discovery on your ROS source.
        </Empty>
      )}
    </section>
  );
}

function frameRows(frames: readonly Frame[]) {
  const byParent = new Map<string, Frame[]>();
  const visited = new Set<string>();
  const byId = new Map(frames.map((frame) => [frame.id, frame]));
  const ordered: { frame: Frame; depth: number }[] = [];
  for (const frame of frames) {
    const parent = frame.parent ?? "";
    const siblings = byParent.get(parent);
    if (siblings) siblings.push(frame);
    else byParent.set(parent, [frame]);
  }
  function visit(root: Frame) {
    const stack = [{ frame: root, depth: 0 }];
    while (stack.length) {
      const row = stack.pop();
      if (!row || visited.has(row.frame.id)) continue;
      visited.add(row.frame.id);
      ordered.push(row);
      const children = byParent.get(row.frame.id) ?? [];
      for (const frame of [...children].reverse())
        stack.push({ frame, depth: row.depth + 1 });
    }
  }
  for (const frame of frames)
    if (!frame.parent || !byId.has(frame.parent)) visit(frame);
  for (const frame of frames) visit(frame);
  return ordered;
}

function FramePath({
  frames,
  source,
  cursor,
  onPath,
}: {
  frames: readonly Frame[];
  source: string;
  cursor: string | null;
  onPath: (path: readonly string[]) => void;
}) {
  const [from, setFrom] = useState("");
  const [to, setTo] = useState("");
  const [at, setAt] = useState("");
  const lookup = useMutation({
    mutationFn: () =>
      readApi(
        api.POST("/api/v1/tf/lookup", {
          params: sourceParams(source),
          body: {
            source_frame: from,
            target_frame: to,
            at: at ? new Date(at).toISOString() : cursor,
          },
        }),
      ),
  });
  const choices = [
    ...new Set(
      frames.flatMap((frame) =>
        frame.parent ? [frame.id, frame.parent] : [frame.id],
      ),
    ),
  ].sort();
  const status = lookup.data?.status;

  return (
    <section className="panel frame-path">
      <header className="panel-heading">
        <h2>Transform lookup</h2>
      </header>
      <form
        onSubmit={(event) => {
          event.preventDefault();
          onPath([]);
          lookup.mutate(undefined, {
            onSuccess: (result) =>
              onPath(result.status === "ok" ? (result.path ?? []) : []),
          });
        }}
      >
        <label>
          From frame
          <select
            value={from}
            onChange={(event) => {
              setFrom(event.target.value);
              lookup.reset();
              onPath([]);
            }}
            required
          >
            <option value="">Select a frame</option>
            {choices.map((choice) => (
              <option key={choice}>{choice}</option>
            ))}
          </select>
        </label>
        <label>
          To frame
          <select
            value={to}
            onChange={(event) => {
              setTo(event.target.value);
              lookup.reset();
              onPath([]);
            }}
            required
          >
            <option value="">Select a frame</option>
            {choices.map((choice) => (
              <option key={choice}>{choice}</option>
            ))}
          </select>
        </label>
        <label>
          Time (optional)
          <input
            type="datetime-local"
            step="0.001"
            value={at}
            onChange={(event) => {
              setAt(event.target.value);
              lookup.reset();
              onPath([]);
            }}
          />
        </label>
        <small className="tf-time">
          {at
            ? "Using local time. Clear the field to restore the default."
            : cursor
              ? "Using timeline position · " + displayTime(cursor)
              : "Using the latest transform. Enter local time to inspect history."}
        </small>
        <button
          className="button"
          type="submit"
          disabled={!from || !to || lookup.isPending}
        >
          {lookup.isPending ? "Checking…" : "Find transform"}
        </button>
        {lookup.isError && (
          <p className="inline-error" role="alert">
            Could not check the transform.
          </p>
        )}
        {lookup.data && status && (
          <output>
            <strong>
              {status === "ok" ? "Transform available" : formatTypeName(status)}
            </strong>
            {lookup.data.affected_frame && (
              <span>{lookup.data.affected_frame}</span>
            )}
            {!!lookup.data.path?.length && (
              <span>{lookup.data.path.join(" → ")}</span>
            )}
            {lookup.data.transform && (
              <span>
                Translation:{" "}
                {lookup.data.transform.translation
                  .map((value) => displayNumber(value))
                  .join(", ")}
              </span>
            )}
          </output>
        )}
      </form>
    </section>
  );
}

type FramesProps = {
  frames: readonly Frame[];
  source: string;
  onSelect: SelectEntity;
  selected?: string | undefined;
  snapshotTime: string;
  historical: boolean;
};

export function FramesView(props: FramesProps) {
  // Drop results from the previous source or historical cursor, even if a
  // lookup was in flight as the user moved the timeline.
  const cursor = props.historical ? props.snapshotTime : null;
  return (
    <FrameBrowser
      key={JSON.stringify([props.source, cursor])}
      {...props}
      cursor={cursor}
    />
  );
}

function FrameBrowser({
  cursor,
  frames,
  source,
  onSelect,
  selected,
}: FramesProps & { cursor: string | null }) {
  const [filter, setFilter] = useState("");
  const [tree, setTree] = useState(true);
  const [collapsed, setCollapsed] = useState(new Set<string>());
  const [path, setPath] = useState<readonly string[]>([]);
  const highlighted = new Set(path);
  const ordered = useMemo(() => frameRows(frames), [frames]);
  const filtering = !!filter.trim();
  let hiddenBelow = Infinity;
  const rows = ordered.flatMap(({ frame, depth }, index) => {
    if (depth > hiddenBelow) return [];
    hiddenBelow = Infinity;
    if (!matchesSearch(frame.id + " " + (frame.parent ?? ""), filter))
      return [];
    const branch = (ordered[index + 1]?.depth ?? 0) > depth;
    const folded = tree && !filtering && branch && collapsed.has(frame.id);
    if (folded) hiddenBelow = depth;
    return [{ frame, depth, branch, folded }];
  });
  return (
    <div className="frame-grid">
      <section
        className="panel"
        aria-label={tree ? "Transform tree" : "Transform table"}
      >
        <div className="panel-toolbar">
          <SearchField
            label="Filter TF frames"
            value={filter}
            onChange={setFilter}
          />
          <div className="tf-switch">
            <button
              className="button"
              aria-pressed={tree}
              onClick={() => setTree(true)}
            >
              Tree
            </button>
            <button
              className="button"
              aria-pressed={!tree}
              onClick={() => setTree(false)}
            >
              Table
            </button>
          </div>
        </div>
        {rows.length && tree ? (
          <ul className="tf-list">
            {rows.map(({ frame, depth, branch, folded }) => (
              <li
                key={frame.id}
                data-on-path={highlighted.has(frame.id)}
                data-selected={selected === frame.id}
              >
                <div
                  className="tf-node"
                  style={{ paddingLeft: Math.min(depth, 10) * 16 }}
                >
                  {branch && !filtering ? (
                    <button
                      type="button"
                      aria-expanded={!folded}
                      aria-label={(folded ? "Expand " : "Collapse ") + frame.id}
                      onClick={() =>
                        setCollapsed((before) => {
                          const next = new Set(before);
                          if (folded) next.delete(frame.id);
                          else next.add(frame.id);
                          return next;
                        })
                      }
                    >
                      {folded ? "▸" : "▾"}
                    </button>
                  ) : (
                    <span aria-hidden="true">{depth ? "└" : "·"}</span>
                  )}
                  <button
                    type="button"
                    className="tf-frame"
                    aria-label={frame.id}
                    aria-pressed={selected === frame.id}
                    onClick={() => onSelect({ kind: "frame", id: frame.id })}
                  >
                    <strong>{frame.id}</strong>
                    {frame.parent && <small>Parent {frame.parent}</small>}
                  </button>
                </div>
                <span className="tf-type">
                  {frame.is_static ? "Static" : "Dynamic"}
                  {!!frame.conflicts?.length && (
                    <strong>⚠ {frame.conflicts.length} conflicts</strong>
                  )}
                </span>
                <span>
                  {frame.is_static ? "—" : displayNumber(frame.rate_hz, " Hz")}
                </span>
                <span>{displayAge(frame.age_ms)}</span>
              </li>
            ))}
          </ul>
        ) : rows.length ? (
          <DataTable
            label="Observed transforms"
            columns={[
              "Frame",
              "Parent",
              "Type",
              "Depth",
              "Rate",
              "Age",
              "Conflicts",
            ]}
            rows={rows.map(({ frame, depth }) => ({
              id: frame.id,
              label: frame.id,
              cells: [
                frame.parent ?? "—",
                frame.is_static ? "Static" : "Dynamic",
                depth,
                displayNumber(frame.rate_hz, " Hz"),
                displayAge(frame.age_ms),
                frame.conflicts?.length ?? 0,
              ],
            }))}
            onSelect={(id) => onSelect({ kind: "frame", id })}
            selected={selected}
          />
        ) : (
          <Empty title="No matching TF frames">
            Run a transform broadcaster or adjust the frame filter.
          </Empty>
        )}
      </section>
      <FramePath
        cursor={cursor}
        onPath={setPath}
        frames={frames}
        source={source}
      />
    </div>
  );
}

export function LogsView({
  logs,
  onSelect,
  selected,
}: {
  logs: readonly LogEntry[];
  onSelect: SelectEntity;
  selected?: string | undefined;
}) {
  const [search, setSearch] = useState("");
  const [regex, setRegex] = useState(false);
  const [level, setLevel] = useState("");
  const [paused, setPaused] = useState<readonly LogEntry[] | null>(null);
  const visible = paused ?? logs ?? EMPTY_LOGS;
  const expression = useMemo(() => {
    if (!regex || !search) return null;
    try {
      return new RegExp(search, "i");
    } catch {
      return undefined;
    }
  }, [regex, search]);
  const messages = new Map<string, { log: LogEntry; count: number }>();
  for (const log of visible) {
    if (level && log.level !== level) continue;
    const text = log.node + " " + log.message;
    if (
      expression === undefined ||
      !(expression ? expression.test(text) : matchesSearch(text, search))
    )
      continue;
    const key = logKey(log);
    const group = messages.get(key);
    if (group) group.count++;
    else messages.set(key, { log, count: 1 });
  }
  return (
    <section className="panel">
      <div className="panel-toolbar">
        <SearchField
          label="Filter log messages or nodes"
          value={search}
          onChange={setSearch}
        />
        <label>
          <input
            type="checkbox"
            checked={regex}
            onChange={(event) => setRegex(event.target.checked)}
          />{" "}
          Regex
        </label>
        <label className="select-field">
          <span className="sr-only">Log level</span>
          <select
            value={level}
            onChange={(event) => setLevel(event.target.value)}
          >
            <option value="">All levels</option>
            {LEVELS.map((item) => (
              <option key={item}>{item}</option>
            ))}
          </select>
        </label>
        <button
          className="button"
          type="button"
          onClick={() => setPaused(paused ? null : logs)}
        >
          {paused ? (
            <Play size={15} aria-hidden="true" />
          ) : (
            <Pause size={15} aria-hidden="true" />
          )}
          {paused ? "Resume" : "Pause"}
        </button>
      </div>
      {expression === undefined && (
        <p className="inline-error" role="alert">
          Enter a valid regular expression.
        </p>
      )}
      {messages.size ? (
        <DataTable
          label="Observed ROS logs"
          columns={["Message", "Node", "Level", "Time", "Count"]}
          rows={[...messages].map(([id, { log, count }]) => ({
            id,
            label: log.message || "(empty message)",
            cells: [
              <code>{log.node}</code>,
              <Severity severity={log.level} />,
              displayTime(log.ts),
              count,
            ],
          }))}
          onSelect={(id) => onSelect({ kind: "log", id })}
          selected={selected}
        />
      ) : (
        <Empty title="No matching logs">
          New messages from /rosout will appear here. Check the level and text
          filters.
        </Empty>
      )}
    </section>
  );
}

export function FindingsView({
  findings,
  onSelect,
  selected,
  category,
  onCategory,
}: {
  findings: readonly Finding[];
  onSelect: SelectEntity;
  selected?: string | undefined;
  category: string;
  onCategory: (category: string) => void;
}) {
  const [filter, setFilter] = useState("");
  const [severity, setSeverity] = useState("");
  const [status, setStatus] = useState("");
  const categories = [
    ...new Set(
      [...findings.map((finding) => finding.category), category].filter(
        Boolean,
      ),
    ),
  ].sort();
  const filtered = findings.filter(
    (item) =>
      (!severity || item.severity === severity) &&
      (!category || item.category === category) &&
      (!status || item.status === status) &&
      matchesSearch(
        [item.rule_id, item.title, ...item.entities].join(" "),
        filter,
      ),
  );
  return (
    <section className="panel">
      <div className="panel-toolbar">
        <SearchField
          label="Filter by rule, finding, or entity"
          value={filter}
          onChange={setFilter}
        />
        <label className="select-field">
          <span className="sr-only">Finding severity</span>
          <select
            value={severity}
            onChange={(event) => setSeverity(event.target.value)}
          >
            <option value="">All severities</option>
            <option>critical</option>
            <option>error</option>
            <option>warning</option>
            <option>info</option>
          </select>
        </label>
        <label className="select-field">
          <span className="sr-only">Finding category</span>
          <select
            value={category}
            onChange={(event) => onCategory(event.target.value)}
          >
            <option value="">All categories</option>
            {categories.map((item) => (
              <option key={item}>{item}</option>
            ))}
          </select>
        </label>
        <label className="select-field">
          <span className="sr-only">Finding status</span>
          <select
            value={status}
            onChange={(event) => setStatus(event.target.value)}
          >
            <option value="">All statuses</option>
            {Object.entries(FINDING_STATUS_LABELS).map(([value, label]) => (
              <option key={value} value={value}>
                {label}
              </option>
            ))}
          </select>
        </label>
      </div>
      {filtered.length ? (
        <DataTable
          label="ROS findings"
          columns={[
            "Finding",
            "Rule",
            "Severity",
            "Category",
            "Status",
            "Last seen",
          ]}
          rows={filtered.map((finding) => ({
            id: finding.id,
            label: finding.title,
            cells: [
              <code>{finding.rule_id}</code>,
              <Severity severity={finding.severity} />,
              formatTypeName(finding.category),
              FINDING_STATUS_LABELS[finding.status],
              displayTime(finding.last_seen),
            ],
          }))}
          onSelect={(id) => onSelect({ kind: "finding", id })}
          selected={selected}
        />
      ) : (
        <Empty title="No matching findings">
          Adjust the filters or run Doctor to evaluate the latest snapshot.
        </Empty>
      )}
    </section>
  );
}

export function SettingsView({
  theme,
  onTheme,
  version,
  snapshot,
  onSetup,
}: {
  theme: "dark" | "light";
  onTheme: (theme: "dark" | "light") => void;
  version?: string | undefined;
  snapshot: Snapshot | undefined;
  onSetup: () => void;
}) {
  const budget = useQuery({
    queryKey: ["observer-budget"],
    queryFn: () => readApi(api.GET("/api/v1/settings/observer-budget")),
    staleTime: Infinity,
  }).data;
  return (
    <div className="overview-grid">
      <section className="panel">
        <header className="panel-heading">
          <h2>Appearance</h2>
        </header>
        <div className="settings-row">
          <label htmlFor="theme">Dashboard theme</label>
          <select
            id="theme"
            value={theme}
            onChange={(event) =>
              onTheme(event.target.value === "light" ? "light" : "dark")
            }
          >
            <option value="dark">Dark</option>
            <option value="light">Light</option>
          </select>
        </div>
      </section>
      <section className="panel">
        <header className="panel-heading">
          <h2>Server and source</h2>
        </header>
        <Details
          values={[
            ["Server version", version ?? "—"],
            ["Source ID", snapshot?.source_id ?? "Disconnected"],
            ["ROS distribution", snapshot?.ros_distro ?? "—"],
            ["RMW", snapshot?.rmw ?? "—"],
            ["Domain ID", snapshot?.domain_id ?? "—"],
          ]}
        />
      </section>
      <ProviderSettings />
      {budget && (
        <section className="panel">
          <header className="panel-heading">
            <h2>Default live observer budget</h2>
          </header>
          <Details
            values={[
              ["CPU per core", displayNumber(budget.max_cpu_percent, "%")],
              [
                "Resident memory",
                displayNumber(
                  budget.max_memory_bytes == null
                    ? null
                    : budget.max_memory_bytes / 1_000_000,
                  " MB",
                ),
              ],
              ["Received data", displayBandwidth(budget.max_bandwidth_bytes_s)],
            ]}
          />
        </section>
      )}
      <section className="panel">
        <header className="panel-heading">
          <h2>Local diagnostics</h2>
        </header>
        <p className="settings-copy">
          <CircleCheck size={17} aria-hidden="true" /> Dashboard requests and
          evidence stay with the local server.
        </p>
        <p className="settings-copy">
          Finding explanations use evaluated rules and recorded evidence.
        </p>
        <LocalDiagnosticsSettings />
      </section>
      <section className="panel">
        <header className="panel-heading">
          <h2>Setup</h2>
        </header>
        <button type="button" className="button" onClick={onSetup}>
          First-run setup
        </button>
      </section>
    </div>
  );
}
