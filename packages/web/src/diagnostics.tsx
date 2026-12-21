import { useMemo, useState } from "react";
import { displayTime, type Snapshot } from "./data";
import { Severity } from "./ui";

type Status = NonNullable<Snapshot["diagnostics"]>[number];
type Level = Status["level"];
type Group = {
  level: Level;
  statuses: Status[];
  children: Map<string, Group>;
};

const priority: Record<Level, number> = {
  ok: 0,
  unknown: 1,
  warning: 2,
  stale: 3,
  error: 4,
};

function groupAt(groups: Map<string, Group>, name: string, level: Level) {
  const group = groups.get(name);
  if (!group) {
    const created: Group = { level, statuses: [], children: new Map() };
    groups.set(name, created);
    return created;
  }
  if (priority[level] > priority[group.level]) group.level = level;
  return group;
}

function groupStatuses(statuses: readonly Status[]) {
  const topics = new Map<string, Group>();
  for (const status of statuses) {
    let group = groupAt(topics, status.topic, status.level);
    const parts = status.name.split("/").filter(Boolean);
    for (const part of parts.length ? parts : [status.name]) {
      group = groupAt(group.children, part, status.level);
    }
    group.statuses.push(status);
  }
  return [...topics].sort(([left], [right]) => right.localeCompare(left));
}

function StatusDetails({ status }: { status: Status }) {
  const time = Date.parse(status.received_at);
  return (
    <dl className="details diagnostic-details">
      <div>
        <dt>{status.name}</dt>
        <dd>
          <Severity severity={status.level} /> {status.message}
        </dd>
      </div>
      <div>
        <dt>Received</dt>
        <dd>
          {Number.isFinite(time) ? (
            <time dateTime={status.received_at} title={status.received_at}>
              {displayTime(status.received_at)}
            </time>
          ) : (
            "—"
          )}
        </dd>
      </div>
      {status.values?.map(({ key, value }, index) => (
        <div key={JSON.stringify([key, index])}>
          <dt>{key}</dt>
          <dd>{value}</dd>
        </div>
      ))}
    </dl>
  );
}

function Disclosure({
  name,
  group,
  topic = false,
}: {
  name: string;
  group: Group;
  topic?: boolean;
}) {
  const [open, setOpen] = useState(topic);
  return (
    <li>
      <details
        open={open}
        onToggle={(event) => setOpen(event.currentTarget.open)}
      >
        <summary>
          <span className="diagnostic-label">
            {topic ? <code>{name}</code> : name}
          </span>
          <Severity severity={group.level} />
        </summary>
        {open && (
          <>
            {group.statuses.map((status, index) => (
              <StatusDetails
                key={JSON.stringify([status.name, index])}
                status={status}
              />
            ))}
            {group.children.size > 0 && (
              <ul className="diagnostic-list">
                {[...group.children]
                  .sort(([left], [right]) => left.localeCompare(right))
                  .map(([name, group]) => (
                    <Disclosure key={name} name={name} group={group} />
                  ))}
              </ul>
            )}
          </>
        )}
      </details>
    </li>
  );
}

export function DiagnosticsPanel({
  statuses,
}: {
  statuses: Snapshot["diagnostics"];
}) {
  const topics = useMemo(() => groupStatuses(statuses ?? []), [statuses]);
  return (
    <section
      className="panel diagnostics-panel"
      aria-labelledby="diagnostics-title"
    >
      <header className="panel-heading">
        <h2 id="diagnostics-title">Diagnostics</h2>
      </header>
      {topics.length ? (
        <ul className="diagnostic-list">
          {topics.map(([name, group]) => (
            <Disclosure key={name} name={name} group={group} topic />
          ))}
        </ul>
      ) : (
        <p className="diagnostics-empty">No diagnostic statuses received.</p>
      )}
    </section>
  );
}
