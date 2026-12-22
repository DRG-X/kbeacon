import { Documentation } from "./documentation";
import { useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Clipboard, ListTree, X } from "lucide-react";

import {
  api,
  displayAge,
  displayBandwidth,
  displayNumber,
  displayTime,
  FINDING_STATUS_LABELS,
  formatTypeName,
  logKey,
  readApi,
  sourceParams,
  type Finding,
  type LogEntry,
  type RosNode,
  type Snapshot,
  type Topic,
} from "./data";
import { Details, Empty, Severity } from "./ui";
import type { components } from "./generated/api";
import type { Entity, SelectEntity } from "./views";

function CopyButton({ text, label }: { text: string; label: string }) {
  const [feedback, setFeedback] = useState("");
  return (
    <span className="copy-action">
      <button
        type="button"
        className="button"
        onClick={() => {
          void navigator.clipboard.writeText(text).then(
            () => setFeedback("Copied"),
            () => setFeedback("Could not copy"),
          );
        }}
      >
        <Clipboard size={14} aria-hidden="true" /> {label}
      </button>
      <span className="copy-feedback" role="status">
        {feedback}
      </span>
    </span>
  );
}

function RelatedFindings({
  findings,
  onSelect,
}: {
  findings: Finding[];
  onSelect: SelectEntity;
}) {
  if (!findings.length) return null;
  return (
    <section className="inspect-section">
      <h3>Related findings</h3>
      <ul className="plain-list">
        {findings.map((finding) => (
          <li key={finding.id}>
            <button
              className="text-button"
              type="button"
              onClick={() => onSelect({ kind: "finding", id: finding.id })}
            >
              <span className="mono">{finding.rule_id}</span> {finding.title}
            </button>
          </li>
        ))}
      </ul>
    </section>
  );
}

function NodeInspector({
  node,
  logs,
  onSelect,
}: {
  node: RosNode;
  logs: readonly LogEntry[];
  onSelect: SelectEntity;
}) {
  const nodeLogs = logs.filter(
    (log) => log.node === node.fqn || log.node === node.name,
  );
  return (
    <>
      <Details
        values={[
          ["Namespace", node.namespace],
          ["Lifecycle", node.lifecycle_state ?? "Unknown"],
          ["PID", node.pid ?? "—"],
          ["CPU", displayNumber(node.cpu_percent, "%")],
          [
            "Memory",
            node.memory_bytes == null
              ? "—"
              : displayNumber(node.memory_bytes / 1024 ** 2, " MiB"),
          ],
          [
            "Source",
            node.source_anchor ? (
              <code>
                {node.source_anchor.file}:{node.source_anchor.line}
              </code>
            ) : (
              "—"
            ),
          ],
        ]}
      />
      <section className="inspect-section">
        <h3>Endpoints</h3>
        {node.endpoints?.length ? (
          <ul className="plain-list">
            {node.endpoints.map((endpoint) => (
              <li key={endpoint.gid}>
                <button
                  type="button"
                  className="entity"
                  onClick={() =>
                    onSelect({ kind: "topic", id: endpoint.topic })
                  }
                >
                  {endpoint.topic}
                </button>
                <small>
                  {endpoint.kind} · {endpoint.type}
                </small>
              </li>
            ))}
          </ul>
        ) : (
          <p className="muted">None observed.</p>
        )}
      </section>
      <section className="inspect-section">
        <h3>Services and actions</h3>
        <Details
          values={[
            [
              "Services",
              node.services?.map(({ name }) => name).join(", ") || "—",
            ],
            [
              "Clients",
              node.clients?.map(({ name }) => name).join(", ") || "—",
            ],
            [
              "Action servers",
              node.action_servers?.map(({ name }) => name).join(", ") || "—",
            ],
            [
              "Action clients",
              node.action_clients?.map(({ name }) => name).join(", ") || "—",
            ],
          ]}
        />
      </section>
      <section className="inspect-section">
        <h3>Parameters</h3>
        {node.parameters?.length ? (
          <>
            <Details
              values={node.parameters.map((parameter) => [
                parameter.name,
                <code title={parameter.type ?? undefined}>
                  {JSON.stringify(parameter.value)}
                </code>,
              ])}
            />
            <CopyButton
              label="Copy parameters"
              text={JSON.stringify(
                Object.fromEntries(
                  node.parameters.map(({ name, value }) => [name, value]),
                ),
                null,
                2,
              )}
            />
          </>
        ) : (
          <p className="muted">No parameter values in this snapshot.</p>
        )}
      </section>
      <section className="inspect-section">
        <h3>Latest node logs</h3>
        {nodeLogs.length ? (
          <ul className="plain-list">
            {nodeLogs.slice(0, 8).map((log, index) => (
              <li key={logKey(log) + index}>
                <button
                  type="button"
                  className="text-button"
                  onClick={() => onSelect({ kind: "log", id: logKey(log) })}
                >
                  {log.message}
                </button>
              </li>
            ))}
          </ul>
        ) : (
          <p className="muted">No matching log messages.</p>
        )}
      </section>
    </>
  );
}

type QosRole = components["schemas"]["QosAdvice"]["role"];
const QOS_ROLES: Record<QosRole, string> = {
  sensor_data: "Sensor data",
  command: "Command",
  state: "State or status",
  latched: "Latched state",
  large_camera: "Large camera stream",
};

function TopicInspector({ topic, source }: { topic: Topic; source: string }) {
  const [role, setRole] = useState<QosRole | "">("");
  const {
    data: qos,
    isPending,
    isError,
    refetch,
  } = useQuery({
    queryKey: ["qos", source, topic.name, role],
    queryFn: () =>
      readApi(
        api.GET("/api/v1/qos/{topic}", {
          params: {
            query: { ...sourceParams(source).query, role: role || null },
            path: { topic: topic.name },
          },
        }),
      ),
    refetchInterval: 2_000,
  });
  const incompatible = [
    ...new Set(
      qos?.pairs
        .filter((pair) => pair.reliability === "incompatible")
        .map((pair) => pair.subscription.node_fqn),
    ),
  ];
  const workspace = useQuery({
    queryKey: ["workspace"],
    queryFn: () => readApi(api.GET("/api/v1/workspace")),
    enabled: incompatible.length > 0,
    retry: false,
  });
  const preview = useMutation({
    mutationFn: (subscriber: string) =>
      readApi(
        api.POST("/api/v1/workspace/qos/preview", {
          params: sourceParams(source),
          body: { topic: topic.name, subscriber },
        }),
      ),
  });
  const stats = topic.stats;
  return (
    <>
      <Details
        values={[
          ["Message types", <code>{topic.types.join(", ")}</code>],
          [
            "Monitoring",
            stats ? formatTypeName(stats.monitor_mode) : "Unsampled",
          ],
          ["Average rate", displayNumber(stats?.hz_avg, " Hz")],
          ["Minimum rate", displayNumber(stats?.hz_min, " Hz")],
          ["Maximum rate", displayNumber(stats?.hz_max, " Hz")],
          ["Bandwidth", displayBandwidth(stats?.bw_bytes_s)],
          ["Last message", displayAge(stats?.last_msg_age_ms)],
          [
            "Latency p50 / p95 / p99",
            stats?.latency_ms
              ? [
                  stats.latency_ms.p50,
                  stats.latency_ms.p95,
                  stats.latency_ms.p99,
                ]
                  .map((value) => displayNumber(value, " ms"))
                  .join(" / ")
              : "—",
          ],
        ]}
      />
      {stats?.window_approximate && (
        <p className="muted" role="status">
          This window starts within a dense burst. Counts and rates may include
          up to 250 ms of earlier traffic.
        </p>
      )}
      <section className="inspect-section">
        <h3>QoS endpoint capabilities</h3>
        {isPending && (
          <p className="muted" role="status">
            Loading endpoint QoS…
          </p>
        )}
        {isError && (
          <p className="inline-error">
            Could not read QoS.{" "}
            <button
              className="text-button"
              type="button"
              onClick={() => void refetch()}
            >
              Retry
            </button>
          </p>
        )}
        {qos && (
          <ul className="plain-list">
            {[...qos.publishers, ...qos.subscriptions].map((endpoint) => (
              <li key={endpoint.gid}>
                <code>{endpoint.node_fqn}</code>
                <small>
                  {endpoint.kind} · {formatTypeName(endpoint.qos.reliability)} ·{" "}
                  {formatTypeName(endpoint.qos.durability)}
                </small>
              </li>
            ))}
          </ul>
        )}
        {qos && !qos.publishers.length && !qos.subscriptions.length && (
          <p className="muted">No endpoints observed.</p>
        )}
        {qos && qos.pairs.length > 0 && (
          <>
            <h3>Pairwise reliability</h3>
            <ul className="plain-list">
              {qos.pairs.map((pair) => (
                <li key={pair.publisher.gid + pair.subscription.gid}>
                  <code>
                    {pair.publisher.node_fqn} → {pair.subscription.node_fqn}
                  </code>
                  <span>{formatTypeName(pair.reliability)}</span>
                </li>
              ))}
            </ul>
          </>
        )}
      </section>
      <section className="inspect-section">
        <h3>QoS Advisor</h3>
        <label>
          Topic role{" "}
          <select
            value={role}
            onChange={(event) => setRole(event.target.value as QosRole | "")}
          >
            <option value="">Automatic</option>
            {Object.entries(QOS_ROLES).map(([value, label]) => (
              <option key={value} value={value}>
                {label}
              </option>
            ))}
          </select>
        </label>
        {qos?.advice ? (
          <>
            <p>
              {QOS_ROLES[qos.advice.role]} · {qos.advice.reason}
              {qos.advice.confidence != null &&
                ` · ${Math.round(qos.advice.confidence * 100)}% confidence`}
            </p>
            <p>{qos.advice.rationale}</p>
            <p className="mono">
              {formatTypeName(qos.advice.profile.reliability)} ·{" "}
              {formatTypeName(qos.advice.profile.durability)} · depth{" "}
              {qos.advice.profile.depth}
            </p>
          </>
        ) : qos ? (
          <p className="muted">
            Choose a topic role to see a recommended profile.
          </p>
        ) : null}
        {workspace.data?.source_preview &&
          incompatible.map((subscriber) => (
            <button
              className="button"
              key={subscriber}
              type="button"
              disabled={preview.isPending}
              onClick={() => preview.mutate(subscriber)}
            >
              Preview QoS fix for <code>{subscriber}</code>
            </button>
          ))}
        {preview.isPending && <p role="status">Preparing QoS diff…</p>}
        {preview.isError && (
          <p role="alert">
            Could not match this subscription to a supported workspace
            declaration.
          </p>
        )}
        {preview.data && (
          <details className="evidence" open>
            <summary>QoS fix preview</summary>
            <p>
              Change {preview.variables} to best effort where dropped messages
              are acceptable.
            </p>
            <pre className="workspace-diff" aria-label="QoS diff" tabIndex={0}>
              {preview.data.diff}
            </pre>
            <p>
              Review digest <code>{preview.data.digest}</code>
            </p>
          </details>
        )}
      </section>
      <section className="inspect-section">
        <h3>Captured samples</h3>
        {topic.samples?.length ? (
          topic.samples
            .slice(-5)
            .reverse()
            .map((sample, index) => (
              <details key={sample.ts + index} className="evidence">
                <summary>
                  {displayTime(sample.ts)}
                  {sample.truncated ? " · truncated" : ""}
                </summary>
                <pre>{JSON.stringify(sample.value, null, 2)}</pre>
              </details>
            ))
        ) : (
          <p className="muted">No sampled payloads in the current capture.</p>
        )}
      </section>
    </>
  );
}

function FindingInspector({
  finding,
  snapshot,
}: {
  finding: Finding;
  snapshot: Snapshot;
}) {
  const queryClient = useQueryClient();
  const acknowledgement = useMutation({
    mutationFn: (acknowledged: boolean) =>
      readApi(
        api.POST("/api/v1/findings/{finding_id}/acknowledgement", {
          params: {
            path: { finding_id: finding.id },
            query: { source: snapshot.source_id },
          },
          body: { acknowledged },
        }),
      ),
    onSuccess: () =>
      queryClient.invalidateQueries({
        queryKey: ["findings", snapshot.source_id],
      }),
  });
  const explain = useMutation({
    mutationFn: () =>
      readApi(
        api.POST("/api/v1/ai/explain", {
          body: { finding_id: finding.id, source: snapshot.source_id },
        }),
      ),
  });
  const guidance = useQuery({
    queryKey: ["rule-guidance", finding.rule_id, snapshot.ros_distro],
    enabled: explain.isSuccess,
    staleTime: Infinity,
    retry: false,
    queryFn: () =>
      readApi(
        api.POST("/api/v1/kb/search", {
          body: { query: finding.rule_id, distro: snapshot.ros_distro },
        }),
      ),
  });
  const guide = guidance.data?.items.find((item) =>
    item.related_rules.includes(finding.rule_id),
  );
  const issue = [
    "# " + finding.title,
    finding.rule_id + " · " + finding.severity + " · " + finding.status,
    finding.summary,
    `Environment: ${snapshot.ros_distro}, ${snapshot.rmw}, domain ${snapshot.domain_id}`,
    "Entities: " + finding.entities.join(", "),
    ...finding.evidence.map(
      (evidence) => evidence.id + ": " + JSON.stringify(evidence.payload),
    ),
    ...(finding.fixes ?? []).map((fix) => fix.title),
  ].join("\n\n");
  return (
    <>
      <div className="finding-lead">
        <Severity severity={finding.severity} />
        <code>{finding.rule_id}</code>
      </div>
      <p className="finding-summary">{finding.summary}</p>
      <Details
        values={[
          ["Category", formatTypeName(finding.category)],
          ["Status", FINDING_STATUS_LABELS[finding.status]],
          ["First seen", displayTime(finding.first_seen)],
          ["Last seen", displayTime(finding.last_seen)],
          ["Occurrences", displayNumber(finding.occurrences)],
          ["Rule confidence", displayNumber(finding.confidence * 100, "%")],
        ]}
      />
      <section className="inspect-section">
        <h3>Evidence</h3>
        {finding.evidence.map((evidence) => (
          <details className="evidence" key={evidence.id}>
            <summary>
              <ListTree size={15} aria-hidden="true" />
              <small>{formatTypeName(evidence.kind)}</small>
            </summary>
            <code>{evidence.id}</code>
            <pre>{JSON.stringify(evidence.payload, null, 2)}</pre>
          </details>
        ))}
      </section>
      {finding.code_refs?.length ? (
        <section className="inspect-section">
          <h3>Source references</h3>
          {finding.code_refs.map((reference) => (
            <code key={reference.file + ":" + reference.line}>
              {reference.file}:{reference.line}
            </code>
          ))}
        </section>
      ) : null}
      <section className="inspect-section">
        <h3 id="signal-fix" tabIndex={-1}>
          Fix hints
        </h3>
        {(finding.fixes ?? []).map((fix) => (
          <div className="fix" key={fix.id}>
            <strong>{fix.title}</strong>
            {fix.command && <pre>{fix.command}</pre>}
          </div>
        ))}
        {!finding.fixes?.length && (
          <p className="muted">This rule did not return a fix hint.</p>
        )}
      </section>
      <div className="inspect-section">
        <div className="inspect-actions">
          <button
            type="button"
            className="button button-primary"
            onClick={() => explain.mutate()}
            disabled={explain.isPending}
          >
            {explain.isPending ? "Explaining…" : "Explain"}
          </button>
          {(finding.status === "open" || finding.status === "ack") && (
            <button
              type="button"
              className="button"
              onClick={() => acknowledgement.mutate(finding.status !== "ack")}
              disabled={acknowledgement.isPending}
            >
              {finding.status === "ack"
                ? "Clear acknowledgement"
                : "Acknowledge"}
            </button>
          )}
          <CopyButton label="Copy as issue" text={issue} />
        </div>
        {acknowledgement.isError && (
          <p className="inline-error" role="alert">
            Could not update the finding status.
          </p>
        )}
        {explain.isError && (
          <p className="inline-error" role="alert">
            The local explanation could not be loaded.
          </p>
        )}
        {explain.data && (
          <div className="explanation" role="status">
            <strong>Local rule explanation</strong>
            <p>{explain.data.summary}</p>
            {guide && (
              <section aria-label="Reference checks">
                <h3>What to check next</h3>
                <ul>
                  {guide.checks.map((check) => (
                    <li key={check}>{check}</li>
                  ))}
                </ul>
                {guide.links
                  .filter((url) => url.startsWith("https://"))
                  .map((url, index) => (
                    <p key={url}>
                      <a href={url} target="_blank" rel="noopener noreferrer">
                        {guide.title} · Reference {index + 1}
                      </a>
                    </p>
                  ))}
              </section>
            )}
            {guidance.data?.items.map((item) =>
              item.document ? (
                <Documentation key={item.id} reference={item.document} />
              ) : null,
            )}
            {guidance.isError && <p>Local reference checks are unavailable.</p>}
            {explain.data.evidence.map((evidence) => (
              <details key={evidence.id} className="evidence">
                <summary>{evidence.id}</summary>
                <pre>{JSON.stringify(evidence.payload, null, 2)}</pre>
              </details>
            ))}
          </div>
        )}
      </div>
    </>
  );
}

export function Inspector({
  historical,
  entity,
  snapshot,
  findings,
  logs,
  onSelect,
  onClose,
}: {
  entity: Entity;
  snapshot: Snapshot;
  findings: readonly Finding[];
  logs: readonly LogEntry[];
  onSelect: SelectEntity;
  historical: boolean;
  onClose: () => void;
}) {
  const node =
    entity.kind === "node"
      ? snapshot.nodes?.find(({ fqn }) => fqn === entity.id)
      : undefined;
  const topic =
    entity.kind === "topic"
      ? snapshot.topics?.find(({ name }) => name === entity.id)
      : undefined;
  const frame =
    entity.kind === "frame"
      ? snapshot.tf?.frames?.find(({ id }) => id === entity.id)
      : undefined;
  const finding =
    entity.kind === "finding"
      ? findings.find(({ id }) => id === entity.id)
      : undefined;
  const log =
    entity.kind === "log"
      ? logs.find((item) => logKey(item) === entity.id)
      : undefined;
  const title = finding?.title ?? (log ? log.node : entity.id);
  const shellName = "'" + entity.id.replaceAll("'", "'\"'\"'") + "'";
  const related = findings.filter((item) => item.entities.includes(entity.id));

  return (
    <aside className="panel inspector" aria-label={entity.kind + " inspector"}>
      <header className="panel-heading">
        <div>
          <span className="muted inspect-kind">{entity.kind}</span>
          <h2 className={finding ? "" : "mono"}>{title}</h2>
        </div>
        <button
          type="button"
          className="icon-button"
          aria-label="Close inspector"
          onClick={onClose}
        >
          <X size={18} aria-hidden="true" />
        </button>
      </header>
      {(node || topic || frame) && (
        <div className="inspect-actions inspect-section">
          <CopyButton label="Copy name" text={entity.id} />
          {(node || topic) && (
            <CopyButton
              label="Copy ROS command"
              text={`ros2 ${entity.kind} info ${shellName}`}
            />
          )}
        </div>
      )}
      {node && <NodeInspector node={node} logs={logs} onSelect={onSelect} />}
      {topic && historical && (
        <Details
          values={[
            ["Selected topic", topic.name],
            ["Observed rate", displayNumber(topic.stats?.hz_avg, " Hz")],
            ["Mode", "Paused · resume for live tools"],
          ]}
        />
      )}
      {topic && !historical && (
        <TopicInspector
          key={JSON.stringify([snapshot.source_id, topic.name])}
          topic={topic}
          source={snapshot.source_id}
        />
      )}
      {frame && (
        <Details
          values={[
            ["Parent", frame.parent ?? "—"],
            ["Mode", frame.is_static ? "Static" : "Dynamic"],
            ["Rate", displayNumber(frame.rate_hz, " Hz")],
            ["Age", displayAge(frame.age_ms)],
            ["Stamp", frame.last_stamp ?? "—"],
            ["Conflicting parents", frame.conflicts?.join(", ") || "—"],
          ]}
        />
      )}
      {finding && historical && (
        <div className="inspect-section">
          <p>{finding.summary}</p>
          {finding.evidence.map((e) => (
            <details className="evidence" key={e.id}>
              <summary>{e.id}</summary>
              <pre>{JSON.stringify(e.payload, null, 2)}</pre>
            </details>
          ))}
          <h3 id="signal-fix" tabIndex={-1}>
            Fix hints
          </h3>
          {finding.fixes?.map((f) => (
            <p key={f.id}>{f.title}</p>
          ))}
          <p>Resume to use live tools.</p>
        </div>
      )}
      {finding && !historical && (
        <FindingInspector
          key={JSON.stringify([snapshot.source_id, finding.id])}
          finding={finding}
          snapshot={snapshot}
        />
      )}
      {log && (
        <>
          <div className="finding-lead">
            <Severity severity={log.level} />
            <span>{displayTime(log.ts)}</span>
          </div>
          <p className="finding-summary">{log.message}</p>
          {log.source_anchor && (
            <Details
              values={[
                [
                  "Source",
                  <code>
                    {log.source_anchor.file}:{log.source_anchor.line}
                  </code>,
                ],
              ]}
            />
          )}
        </>
      )}
      {related.length > 0 && (
        <RelatedFindings findings={related} onSelect={onSelect} />
      )}
      {!node && !topic && !frame && !finding && !log && (
        <Empty title="Entity unavailable">
          This item is missing from the latest snapshot.
        </Empty>
      )}
    </aside>
  );
}
