import { useEffect, useState, type ReactNode } from "react";
import type { Finding, Snapshot, LogEntry } from "./data";

type Sample = {
  snapshot: Snapshot;
  findings: readonly Finding[];
  logs: readonly LogEntry[];
};
// Keep the observations this tab received. Never interpolate across missing polls.
export function useTimeline(
  snapshot: Snapshot | undefined,
  findings: readonly Finding[],
  logs: readonly LogEntry[],
) {
  const [samples, setSamples] = useState<Sample[]>([]);
  const [cursor, setCursor] = useState<Sample>();
  useEffect(() => {
    if (!snapshot) {
      setSamples([]);
      setCursor(undefined);
      return;
    }
    setSamples((previous) => {
      const last = previous.at(-1)?.snapshot;
      if (
        !last ||
        last.source_id !== snapshot.source_id ||
        Date.parse(last.ts) > Date.parse(snapshot.ts)
      )
        return [{ snapshot, findings, logs }];
      const prior = last.ts === snapshot.ts ? previous.slice(0, -1) : previous;
      return [...prior.slice(-119), { snapshot, findings, logs }];
    });
  }, [snapshot, findings, logs]);
  const frozen =
    cursor && cursor.snapshot.source_id === snapshot?.source_id
      ? samples.find((s) => s.snapshot.ts === cursor.snapshot.ts)
      : undefined;
  return { samples, frozen, setCursor };
}

export function SignalPath({
  finding,
  focus,
  open,
  topic,
}: {
  finding: Finding;
  focus: () => void;
  open: (fix: boolean) => void;
  topic?: string | undefined;
}) {
  return (
    <section aria-label="Evidence chain" className="signal-path">
      {[
        [
          "Observation",
          topic ?? finding.entities[0] ?? finding.category,
          focus,
        ],
        ["Rule", finding.rule_id, () => open(false)],
        [
          "Endpoints",
          finding.entities.filter((id) => id !== topic).join(" → ") ||
            finding.title,
          () => open(false),
        ],
        [
          "Remedy",
          finding.fixes?.[0]?.title ?? "Check guidance",
          () => open(true),
        ],
      ].map(([title, detail, action], i) => (
        <button
          key={i}
          type="button"
          className={i === 1 ? "signal-rule" : ""}
          title={String(detail)}
          onClick={action as () => void}
        >
          <span>
            0{i + 1} / {String(title)}
          </span>
          <b>{String(detail)}</b>
        </button>
      ))}
    </section>
  );
}

export function Dock({ children }: { children: ReactNode }) {
  const [width, setWidth] = useState(390);
  function resize(x: number) {
    setWidth(Math.max(310, Math.min(650, x)));
  }
  return (
    <div className="signal-dock" style={{ width }}>
      <div
        className="split-handle"
        role="separator"
        tabIndex={0}
        aria-orientation="vertical"
        aria-label="Inspector width"
        aria-valuenow={width}
        aria-valuemin={310}
        aria-valuemax={650}
        onKeyDown={(e) => {
          if (e.key === "ArrowLeft" || e.key === "ArrowRight") {
            e.preventDefault();
            resize(width + (e.key === "ArrowLeft" ? 20 : -20));
          }
        }}
        onPointerDown={(e) => e.currentTarget.setPointerCapture(e.pointerId)}
        onPointerMove={(e) => {
          if (e.currentTarget.hasPointerCapture(e.pointerId))
            resize(
              e.currentTarget.parentElement!.getBoundingClientRect().right -
                e.clientX,
            );
        }}
      />
      {children}
    </div>
  );
}
