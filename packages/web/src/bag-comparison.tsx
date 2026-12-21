import { useState } from "react";
import { useMutation } from "@tanstack/react-query";
import { api, displayNumber, readApi } from "./data";
import type { components } from "./generated/api";

type Recording = components["schemas"]["BagOverview"];
type Request = components["schemas"]["BagComparisonRequest"];
type SignalStatistics = components["schemas"]["SignalStatistics"];

function pair(
  baseline: number | null | undefined,
  candidate: number | null | undefined,
  delta?: number | null,
) {
  return (
    <>
      {displayNumber(baseline)} {"→"} {displayNumber(candidate)}
      {delta != null && ` (${delta > 0 ? "+" : ""}${displayNumber(delta)})`}
    </>
  );
}

function signal(stats: SignalStatistics) {
  if (stats.count === 0) return stats.issue ?? "No numeric samples";
  return (
    <>
      {displayNumber(stats.count)} samples · min {displayNumber(stats.minimum)}{" "}
      · max {displayNumber(stats.maximum)} · mean {displayNumber(stats.mean)} ·
      standard deviation {displayNumber(stats.stddev)}
      {stats.issue && <p>{stats.issue}</p>}
    </>
  );
}

export default function BagComparison({
  baseline,
  recordings,
}: {
  baseline: Recording;
  recordings: Recording[];
}) {
  const alternatives = recordings.filter(({ id }) => id !== baseline.id);
  const [selected, setSelected] = useState("");
  const [alignEvents, setAlignEvents] = useState(false);
  const [baselineAnchor, setBaselineAnchor] = useState("");
  const [candidateAnchor, setCandidateAnchor] = useState("");
  const [fields, setFields] = useState("");
  const candidate =
    alternatives.find(({ id }) => id === selected) ?? alternatives[0];
  const comparison = useMutation({
    mutationFn: (body: Request) =>
      readApi(api.POST("/api/v1/bags/compare", { body })),
  });
  const result = comparison.data;
  const compared = recordings.find(({ id }) => id === result?.candidate_bag_id);
  if (!candidate) return null;

  return (
    <section className="panel bag-details" aria-label="Compare recordings">
      <h2>Compare recordings</h2>
      <p>Baseline recording {baseline.label}</p>
      <form
        className="bag-form"
        onSubmit={(event) => {
          event.preventDefault();
          comparison.mutate({
            baseline_bag_id: baseline.id,
            candidate_bag_id: candidate.id,
            fields: fields.trim().split(/\s+/).filter(Boolean),
            ...(alignEvents && {
              baseline_anchor_ns: baselineAnchor,
              candidate_anchor_ns: candidateAnchor,
            }),
          });
        }}
      >
        <label className="bag-field">
          Candidate recording
          <select
            value={candidate.id}
            onChange={(event) => {
              setSelected(event.target.value);
              setCandidateAnchor("");
            }}
          >
            {alternatives.map(({ id, label }) => (
              <option key={id} value={id}>
                {label}
              </option>
            ))}
          </select>
        </label>
        <label className="bag-field">
          Align recordings by
          <select
            value={alignEvents ? "event" : "start"}
            onChange={(event) => setAlignEvents(event.target.value === "event")}
          >
            <option value="start">Start of recording</option>
            <option value="event">Event timestamp</option>
          </select>
        </label>
        {alignEvents && (
          <>
            <label className="bag-field">
              Baseline event timestamp (ns)
              <input
                inputMode="numeric"
                pattern="[0-9]{1,19}"
                required
                value={baselineAnchor}
                placeholder={baseline.start_ns}
                onChange={(event) => setBaselineAnchor(event.target.value)}
              />
            </label>
            <label className="bag-field">
              Candidate event timestamp (ns)
              <input
                inputMode="numeric"
                pattern="[0-9]{1,19}"
                required
                value={candidateAnchor}
                placeholder={candidate.start_ns}
                onChange={(event) => setCandidateAnchor(event.target.value)}
              />
            </label>
          </>
        )}
        <label className="bag-field">
          Numeric fields (optional)
          <input
            value={fields}
            placeholder="/topic:field"
            maxLength={4000}
            onChange={(event) => setFields(event.target.value)}
          />
        </label>
        <button
          className="button"
          disabled={comparison.isPending}
          type="submit"
        >
          Compare
        </button>
      </form>
      {comparison.isPending && <p role="status">Comparing recordings…</p>}
      {comparison.isError && (
        <p role="alert">
          Could not compare these recordings. Check the event timestamps and
          field selectors, then try again.
        </p>
      )}
      {result && (
        <>
          <p role="status">
            {baseline.label} {"→"} {compared?.label ?? "candidate recording"} ·
            {result.alignment.mode === "event"
              ? " Event alignment"
              : " Start alignment"}{" "}
            · {result.alignment.start_ns} to {result.alignment.end_ns} ns
          </p>
          <div className="bag-table">
            <table aria-label="Topic comparison">
              <caption>Baseline → candidate (change)</caption>
              <thead>
                <tr>
                  <th>Topic and type</th>
                  <th>Messages</th>
                  <th>Gaps</th>
                  <th>Rate (Hz)</th>
                </tr>
              </thead>
              <tbody>
                {result.topics.map((topic) => (
                  <tr key={`${topic.topic}:${topic.message_type}`}>
                    <th scope="row">
                      {topic.topic} <small>{topic.message_type}</small>
                    </th>
                    <td>
                      {pair(
                        topic.baseline?.messages,
                        topic.candidate?.messages,
                        topic.messages_delta,
                      )}
                    </td>
                    <td>
                      {pair(
                        topic.baseline?.gaps,
                        topic.candidate?.gaps,
                        topic.gaps_delta,
                      )}
                    </td>
                    <td>
                      {pair(
                        topic.baseline?.rate_hz,
                        topic.candidate?.rate_hz,
                        topic.rate_delta_hz,
                      )}
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
          {result.findings.length > 0 && (
            <ul aria-label="Finding counts">
              {result.findings.map(
                ({ rule_id, baseline: before, candidate: after, delta }) => (
                  <li key={rule_id}>
                    {rule_id} · {pair(before, after, delta)}
                  </li>
                ),
              )}
            </ul>
          )}
          {result.signals.length > 0 && (
            <div className="bag-table">
              <table aria-label="Signal statistics">
                <thead>
                  <tr>
                    <th>Field</th>
                    <th>Baseline</th>
                    <th>Candidate</th>
                  </tr>
                </thead>
                <tbody>
                  {result.signals.map(
                    ({ field, baseline: before, candidate: after }) => (
                      <tr key={field}>
                        <th scope="row">{field}</th>
                        <td>{signal(before)}</td>
                        <td>{signal(after)}</td>
                      </tr>
                    ),
                  )}
                </tbody>
              </table>
            </div>
          )}
        </>
      )}
    </section>
  );
}
