import { useState } from "react";
import { useMutation } from "@tanstack/react-query";
import type { components } from "./generated/api";
import { displayNumber } from "./data";
import { Severity } from "./ui";

type PipelineReport = components["schemas"]["PipelineReport"];

export default function PipelinesView() {
  const [capture, setCapture] = useState("");
  const outcome = useMutation({
    mutationFn: async (input: string) => {
      // Sending the original document preserves 64-bit nanosecond integers.
      const response = await fetch("/api/v1/pipelines/analyze", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: input,
      });
      if (!response.ok)
        throw new Error("Unable to analyze pipeline observations");
      return (await response.json()) as PipelineReport;
    },
  });
  const report = outcome.data;
  const high = Math.max(
    1,
    ...(report?.waterfall.map(({ timing }) => timing.latency_ms?.p95 ?? 0) ??
      []),
  );
  return (
    <section className="panel bag-details">
      <h2>Analyze a correlated event capture</h2>
      <p>
        Provide a JSON document with a pipeline specification and timestamped
        stage events.
      </p>
      <form
        className="bag-form"
        onSubmit={(event) => {
          event.preventDefault();
          outcome.mutate(capture);
        }}
      >
        <label className="bag-field">
          Pipeline capture
          <textarea
            required
            rows={6}
            maxLength={10 * 1024 * 1024}
            value={capture}
            onChange={(event) => setCapture(event.target.value)}
            placeholder={
              '{"spec":{"name":"…","stages":["input","output"]},"events":[…]}'
            }
          />
        </label>
        <button
          type="submit"
          className="button button-primary"
          disabled={outcome.isPending}
        >
          {outcome.isPending ? "Analyzing…" : "Analyze capture"}
        </button>
      </form>
      {outcome.isError && (
        <p role="alert">
          The capture could not be analyzed. Check its stage names and event
          fields.
        </p>
      )}
      {report && (
        <div className="bag-details" aria-live="polite">
          <h2>{report.name}</h2>
          <p>
            {report.end_to_end.sample_count} complete traces
            {report.budget_ms != null
              ? ` · Budget ${displayNumber(report.budget_ms, " ms")}`
              : ""}
          </p>
          <div className="bag-table">
            <table aria-label="Pipeline waterfall">
              <thead>
                <tr>
                  <th>Stage transition</th>
                  <th>Samples</th>
                  <th>p50</th>
                  <th>p95</th>
                  <th>p99</th>
                </tr>
              </thead>
              <tbody>
                {report.waterfall.map(({ from_stage, to_stage, timing }) => (
                  <tr key={`${from_stage}:${to_stage}`}>
                    <th>
                      {from_stage} to {to_stage}
                      <span
                        className="pipeline-bar"
                        aria-hidden="true"
                        style={{
                          width: `${(100 * (timing.latency_ms?.p95 ?? 0)) / high}%`,
                        }}
                      />
                    </th>
                    <td>{timing.sample_count}</td>
                    <td>{displayNumber(timing.latency_ms?.p50, " ms")}</td>
                    <td>{displayNumber(timing.latency_ms?.p95, " ms")}</td>
                    <td>{displayNumber(timing.latency_ms?.p99, " ms")}</td>
                  </tr>
                ))}
                <tr>
                  <th>End to end</th>
                  <td>{report.end_to_end.sample_count}</td>
                  <td>
                    {displayNumber(report.end_to_end.latency_ms?.p50, " ms")}
                  </td>
                  <td>
                    {displayNumber(report.end_to_end.latency_ms?.p95, " ms")}
                  </td>
                  <td>
                    {displayNumber(report.end_to_end.latency_ms?.p99, " ms")}
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
          {report.budget_alert && (
            <section
              aria-label="Pipeline budget finding"
              className="bag-details"
            >
              <h3>
                <Severity severity={report.budget_alert.severity} />{" "}
                {report.budget_alert.rule_id} · Pipeline budget exceeded
              </h3>
              <p>
                {report.budget_alert.trace_count}{" "}
                {report.budget_alert.trace_count === 1 ? "trace" : "traces"}{" "}
                over budget. Trace{" "}
                <code>{report.budget_alert.correlation_id}</code> took at least{" "}
                <code>{report.budget_alert.lower_ns} ns</code>.
              </p>
            </section>
          )}
          <p>
            {
              report.traces.filter(
                (trace) =>
                  trace.budget_status === "uncertain" ||
                  trace.budget_status === "unmeasured",
              ).length
            }{" "}
            uncertain or unmeasured.
          </p>
        </div>
      )}
    </section>
  );
}
