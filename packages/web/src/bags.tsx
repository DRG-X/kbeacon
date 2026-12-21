import { useEffect, useId, useMemo, useRef, useState } from "react";
import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import BagComparison from "./bag-comparison";
import { api, displayNumber, readApi } from "./data";
import type { components } from "./generated/api";

type BagOverview = components["schemas"]["BagOverview"];
type BagPoint = components["schemas"]["BagPoint"];
type BagSliceRequest = components["schemas"]["BagSliceRequest"];
type TimelineWindow = { start_ns: string; end_ns: string };
const REPORT_FORMATS = {
  html: "HTML",
  markdown: "Markdown",
  pdf: "PDF",
} as const;
type ReportFormat = keyof typeof REPORT_FORMATS;

async function downloadBagFile(
  path: string,
  filename: string,
  failureMessage: string,
  body?: BagSliceRequest,
) {
  const response = await fetch(path, {
    method: "POST",
    ...(body && {
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify(body),
    }),
  });
  if (!response.ok) {
    const failure: { detail?: unknown } | null = await response
      .json()
      .catch(() => null);
    throw new Error(
      typeof failure?.detail === "string" ? failure.detail : failureMessage,
    );
  }
  const url = URL.createObjectURL(await response.blob());
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  link.click();
  window.setTimeout(() => URL.revokeObjectURL(url), 1000);
}

function elapsed(timestamp: string, origin: string): string {
  const relative = BigInt(timestamp) - BigInt(origin);
  const magnitude = relative < 0n ? -relative : relative;
  const fraction = (magnitude % 1_000_000_000n)
    .toString()
    .padStart(9, "0")
    .replace(/0+$/, "");
  return `${relative < 0n ? "−" : ""}${magnitude / 1_000_000_000n}${fraction ? "." + fraction : ""} s`;
}

function evidenceWindow(
  bag: BagOverview,
  item: TimelineWindow,
  endExclusive = false,
) {
  const first = BigInt(bag.start_ns);
  const last = BigInt(bag.end_ns) + 1n;
  const start = BigInt(item.start_ns);
  const end = BigInt(item.end_ns) + (endExclusive ? 0n : 1n);
  const startClamped = start < first ? first : start;
  const endClamped = end > last ? last : end;
  return startClamped < endClamped
    ? { start_ns: startClamped.toString(), end_ns: endClamped.toString() }
    : null;
}

function markerPosition(at: bigint, start: bigint, end: bigint): number {
  return Number(((at - start) * 10_000n) / (end - start)) / 100;
}

function BagQuestions({
  bag,
  focusEvidence,
}: {
  bag: BagOverview;
  focusEvidence: (topic: string, window: TimelineWindow) => void;
}) {
  const [question, setQuestion] = useState("");
  const ask = useMutation({
    mutationFn: (text: string) =>
      readApi(
        api.POST("/api/v1/bags/{bag_id}/questions", {
          params: { path: { bag_id: bag.id } },
          body: { question: text },
        }),
      ),
  });
  return (
    <section className="bag-questions" aria-label="Recording questions">
      <form
        className="bag-form"
        onSubmit={(event) => {
          event.preventDefault();
          if (question.trim()) ask.mutate(question.trim());
        }}
      >
        <label className="bag-field">
          Ask about this recording
          <textarea
            placeholder={`How many messages were recorded on ${bag.topics[0]?.name ?? "/topic"}?`}
            rows={2}
            maxLength={2000}
            required
            value={question}
            onChange={(event) => setQuestion(event.target.value)}
          />
        </label>
        <button
          className="button"
          disabled={ask.isPending || !question.trim()}
          type="submit"
        >
          Ask
        </button>
      </form>
      {ask.isPending && <p role="status">Reading recording evidence…</p>}
      {ask.isError && (
        <p role="alert">Could not answer this recording question.</p>
      )}
      {ask.data && (
        <>
          <p role="status">{ask.data.answer}</p>
          {ask.data.unknowns.map((step, index) => (
            <p key={index}>{step}</p>
          ))}
          {ask.data.evidence.map((item) => {
            const start = elapsed(item.start_ns, bag.start_ns);
            const end = elapsed(item.end_ns, bag.start_ns);
            const window = evidenceWindow(
              bag,
              item,
              item.end_ns === item.query_end_ns,
            );
            const name = `${item.query.topic} · ${start === end ? start : `${start} to ${end}`}`;
            return window ? (
              <button
                key={item.id}
                type="button"
                className="button"
                onClick={() => focusEvidence(item.query.topic, window)}
              >
                Show evidence {name}
              </button>
            ) : (
              <p key={item.id}>{name}</p>
            );
          })}
          {ask.data.tool_calls.length > 0 && (
            <details>
              <summary>How I computed this</summary>
              <ul aria-label="Bag tools used">
                {ask.data.tool_calls.map((tool, index) => (
                  <li key={`${tool}-${index}`}>
                    <code>{tool}</code>
                  </li>
                ))}
                {ask.data.evidence.map((item) => (
                  <li key={item.id}>
                    {item.query.aggregation} over{" "}
                    {item.query.field
                      ? `${item.query.topic}:${item.query.field}`
                      : item.query.topic}
                  </li>
                ))}
              </ul>
            </details>
          )}
        </>
      )}
    </section>
  );
}

const CHART_INSET = 14;

function closestSample(offsets: number[], target: number) {
  let low = 0;
  let high = offsets.length - 1;
  while (low < high) {
    const middle = Math.floor((low + high) / 2);
    if ((offsets[middle] ?? 0) < target) low = middle + 1;
    else high = middle;
  }
  return low > 0 &&
    target - (offsets[low - 1] ?? 0) <= (offsets[low] ?? 0) - target
    ? low - 1
    : low;
}

function SeriesChart({
  points,
  bagStart,
}: {
  points: BagPoint[];
  bagStart: string;
}) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const slider = useId();
  const [cursor, setCursor] = useState(0);
  const offsets = useMemo(() => {
    const origin = BigInt(points[0]?.timestamp_ns ?? bagStart);
    return points.map(({ timestamp_ns }) =>
      Number(BigInt(timestamp_ns) - origin),
    );
  }, [points, bagStart]);
  const duration = Math.max(1, offsets.at(-1) ?? 0);
  const sample = points[cursor] ?? points[0];
  const description = sample
    ? `${elapsed(sample.timestamp_ns, bagStart)} · ${sample.value}`
    : "";
  useEffect(() => {
    const context = canvas.current?.getContext("2d");
    if (!context || !canvas.current) return;
    const { width, height } = canvas.current;
    const values = points.map(({ value }) => value);
    const low = Math.min(...values);
    const high = Math.max(...values);
    const scale = Math.max(-low, high) || 1;
    const minimum = low / scale;
    const range = high / scale - minimum || 1;
    context.clearRect(0, 0, width, height);
    context.beginPath();
    context.strokeStyle = "#79d9b5";
    context.lineWidth = 3;
    points.forEach(({ value }, index) => {
      const x =
        CHART_INSET +
        (width - 2 * CHART_INSET) * ((offsets[index] ?? 0) / duration);
      const y =
        height -
        CHART_INSET -
        (height - 2 * CHART_INSET) * ((value / scale - minimum) / range);
      if (index === 0) context.moveTo(x, y);
      else context.lineTo(x, y);
    });
    context.stroke();
    if (points.length === 1) {
      context.fillStyle = context.strokeStyle;
      context.beginPath();
      context.arc(CHART_INSET, height - CHART_INSET, 3, 0, 2 * Math.PI);
      context.fill();
    }
  }, [points, offsets, duration]);
  return (
    <>
      <canvas
        ref={canvas}
        width={950}
        height={210}
        className="bag-series"
        aria-label={`Numeric field series with ${points.length} sampled points`}
        role="img"
        onPointerMove={(event) => {
          const { left, width } = event.currentTarget.getBoundingClientRect();
          const x =
            ((event.clientX - left) / width) * event.currentTarget.width;
          const target =
            ((x - CHART_INSET) /
              (event.currentTarget.width - 2 * CHART_INSET)) *
            duration;
          setCursor(closestSample(offsets, target));
        }}
      />
      <div className="bag-field">
        <label htmlFor={slider}>Inspect sampled value</label>
        <input
          id={slider}
          type="range"
          min={0}
          max={points.length - 1}
          value={cursor}
          aria-valuetext={description}
          disabled={points.length === 1}
          onChange={(event) => setCursor(event.currentTarget.valueAsNumber)}
        />
        <span>{description}</span>
      </div>
    </>
  );
}

function SelectedBag({ bag }: { bag: BagOverview }) {
  const [topic, setTopic] = useState(bag.topics[0]?.name ?? "");
  const [timelineFocus, setTimelineFocus] = useState<{
    window: TimelineWindow;
    evidence: "answer" | "finding" | "log";
  } | null>(null);
  const timelineWindow = timelineFocus?.window;
  const [field, setField] = useState("");
  const [variationFields, setVariationFields] = useState("");
  const [reportFormat, setReportFormat] = useState<ReportFormat>("html");
  const [sliceFormat, setSliceFormat] = useState<"csv" | "parquet">("csv");
  const [sliceStart, setSliceStart] = useState("");
  const [sliceEnd, setSliceEnd] = useState("");
  const timelineHeading = useRef<HTMLHeadingElement>(null);
  const recordedTopics = new Set(bag.topics.map((item) => item.name));
  const path = { bag_id: bag.id };
  const expectedVary = variationFields.trim().split(/\s+/).filter(Boolean);
  const timeline = useQuery({
    queryKey: ["bag-timeline", bag.id, topic, timelineWindow],
    enabled: !!topic,
    queryFn: () =>
      readApi(
        api.GET("/api/v1/bags/{bag_id}/timeline", {
          params: { path, query: { topic, ...timelineWindow } },
        }),
      ),
  });
  const hasRosout = bag.topics.some(
    ({ name, type, count }) =>
      name === "/rosout" && type === "rcl_interfaces/msg/Log" && count > 0,
  );
  const logErrors = useQuery({
    queryKey: ["bag-log-errors", bag.id, timelineWindow],
    enabled: hasRosout,
    retry: false,
    queryFn: () =>
      readApi(
        api.POST("/api/v1/bags/{bag_id}/log-errors", {
          params: { path },
          body: { limit: 100, ...timelineWindow },
        }),
      ),
  });
  const analyze = useMutation({
    mutationFn: () =>
      readApi(
        api.GET("/api/v1/bags/{bag_id}/findings", {
          params: {
            path,
            query: expectedVary.length ? { expected_vary: expectedVary } : {},
          },
        }),
      ),
  });
  const series = useMutation({
    mutationFn: (selector: string) =>
      readApi(
        api.GET("/api/v1/bags/{bag_id}/series", {
          params: { path, query: { field: selector, ...timelineWindow } },
        }),
      ),
  });
  const bins = timeline.data ?? [];
  const maximum = Math.max(1, ...bins.map(({ count }) => count));

  const exportReport = useMutation({
    mutationFn: async (format: ReportFormat) => {
      const query = new URLSearchParams({ format });
      for (const field of expectedVary) query.append("expected_vary", field);
      await downloadBagFile(
        `/api/v1/bags/${encodeURIComponent(bag.id)}/report?${query}`,
        `roslens-bag-report.${format === "markdown" ? "md" : format}`,
        "Could not export this report.",
      );
    },
  });
  const exportSlice = useMutation({
    mutationFn: (selection: BagSliceRequest) =>
      downloadBagFile(
        `/api/v1/bags/${encodeURIComponent(bag.id)}/slice`,
        `roslens-bag-slice.${selection.format}`,
        "Check the numeric field and time range.",
        selection,
      ),
  });
  const effectiveStart = timelineWindow?.start_ns ?? bag.start_ns;
  const effectiveEnd =
    timelineWindow?.end_ns ?? (BigInt(bag.end_ns) + 1n).toString();
  const windowStart = BigInt(effectiveStart);
  const windowEnd = BigInt(effectiveEnd);
  const findingMarkers = new Set<number>();
  for (const item of analyze.data ?? []) {
    if (item.timeline?.topic !== topic) continue;
    const start = BigInt(item.timeline.start_ns);
    const end = BigInt(item.timeline.end_ns);
    if (start >= windowEnd || end < windowStart || windowStart >= windowEnd)
      continue;
    const visibleStart = start > windowStart ? start : windowStart;
    findingMarkers.add(markerPosition(visibleStart, windowStart, windowEnd));
  }
  const recordedErrors = logErrors.data?.markers ?? [];
  const logMarkers = new Set(
    recordedErrors.map(({ timestamp_ns }) =>
      markerPosition(BigInt(timestamp_ns), windowStart, windowEnd),
    ),
  );

  function focusTimeline(
    observedTopic: string,
    observedWindow: TimelineWindow,
    evidence: "answer" | "finding" | "log",
  ) {
    setTopic(observedTopic);
    setTimelineFocus({ window: observedWindow, evidence });
    series.reset();
    timelineHeading.current?.focus();
  }

  return (
    <section className="panel bag-details" aria-label="Indexed bag details">
      <h2>{bag.label}</h2>
      <p>
        {bag.storage} · {displayNumber(bag.duration_s, " s")} ·{" "}
        {displayNumber(bag.size_bytes, " bytes")}
      </p>
      {bag.issues.length > 0 && (
        <ul aria-label="Index issues">
          {bag.issues.map((issue) => (
            <li key={issue}>{issue}</li>
          ))}
        </ul>
      )}
      <div className="bag-table">
        <table aria-label="Recorded topics">
          <thead>
            <tr>
              <th>Topic</th>
              <th>Type</th>
              <th>Messages</th>
              <th>Rate</th>
              <th>Gaps</th>
            </tr>
          </thead>
          <tbody>
            {bag.topics.map((item) => (
              <tr key={`${item.name}:${item.type}`}>
                <td>{item.name}</td>
                <td>{item.type}</td>
                <td>{item.count}</td>
                <td>{displayNumber(item.rate_hz, " Hz")}</td>
                <td>{item.gap_count}</td>
              </tr>
            ))}
          </tbody>
        </table>
      </div>
      <BagQuestions
        bag={bag}
        focusEvidence={(observedTopic, observedWindow) =>
          focusTimeline(observedTopic, observedWindow, "answer")
        }
      />
      <h3 ref={timelineHeading} tabIndex={-1}>
        Recording timeline
      </h3>
      <label className="bag-field">
        Timeline topic
        <select
          value={topic}
          onChange={(event) => setTopic(event.target.value)}
        >
          {[...recordedTopics].map((name) => (
            <option key={name}>{name}</option>
          ))}
        </select>
      </label>
      {timelineFocus && (
        <div className="bag-actions">
          <span>Filtered to the {timelineFocus.evidence} evidence</span>
          <button
            type="button"
            className="button"
            onClick={() => {
              setTimelineFocus(null);
              series.reset();
            }}
          >
            Show full timeline
          </button>
        </div>
      )}
      {timeline.isError ? (
        <p role="alert">Could not load the timeline.</p>
      ) : (
        bins.length > 0 && (
          <>
            <div
              className="bag-timeline"
              role="img"
              aria-label={`Message counts in ${bins.length} bins for ${topic}`}
            >
              {bins.map((bin) => (
                <span
                  key={bin.start_ns}
                  title={`${bin.count} messages`}
                  style={{ height: `${(100 * bin.count) / maximum}%` }}
                />
              ))}
            </div>
            {findingMarkers.size > 0 && (
              <div className="bag-timeline-markers" aria-hidden="true">
                {[...findingMarkers].map((position) => (
                  <span key={position} style={{ left: `${position}%` }} />
                ))}
              </div>
            )}
            {logMarkers.size > 0 && (
              <div
                className="bag-timeline-markers bag-log-error-markers"
                aria-hidden="true"
              >
                {[...logMarkers].map((position) => (
                  <span key={position} style={{ left: `${position}%` }} />
                ))}
              </div>
            )}
          </>
        )
      )}
      {hasRosout && logErrors.isPending && (
        <p role="status">Loading recorded log errors…</p>
      )}
      {logErrors.isError && (
        <p role="alert">Could not load recorded log errors.</p>
      )}
      {logErrors.data &&
        (recordedErrors.length ? (
          <details className="bag-log-errors">
            <summary>
              Recorded log errors ({recordedErrors.length}
              {logErrors.data.truncated ? "+" : ""})
            </summary>
            {logErrors.data.truncated && (
              <p>
                Showing the first {recordedErrors.length} errors in this range.
              </p>
            )}
            <ul aria-label="Recorded /rosout errors">
              {recordedErrors.map((entry, index) => (
                <li key={`${entry.timestamp_ns}:${index}`}>
                  <button
                    type="button"
                    className="text-button"
                    onClick={() => {
                      const window = evidenceWindow(bag, {
                        start_ns: entry.timestamp_ns,
                        end_ns: entry.timestamp_ns,
                      });
                      if (window) focusTimeline("/rosout", window, "log");
                    }}
                  >
                    {entry.level === "fatal" ? "Fatal" : "Error"} ·{" "}
                    {elapsed(entry.timestamp_ns, bag.start_ns)} ·{" "}
                    {entry.logger || "/rosout"}
                  </button>
                  <p>{entry.message}</p>
                </li>
              ))}
            </ul>
          </details>
        ) : (
          <p>No recorded log errors in this range.</p>
        ))}
      <form
        className="bag-form"
        onSubmit={(event) => {
          event.preventDefault();
          series.mutate(field.trim());
        }}
      >
        <label className="bag-field">
          Numeric field
          <input
            placeholder="/topic:pose.position.x"
            required
            value={field}
            disabled={series.isPending}
            onChange={(event) => setField(event.target.value)}
          />
        </label>
        <button className="button" disabled={series.isPending} type="submit">
          Plot field
        </button>
      </form>
      {series.isPending && <p role="status">Sampling numeric field…</p>}
      {series.isError && (
        <p role="alert">This field could not be read as a numeric series.</p>
      )}
      {series.data &&
        (series.data.length ? (
          <SeriesChart
            key={series.submittedAt}
            points={series.data}
            bagStart={bag.start_ns}
          />
        ) : (
          <p>No numeric samples in this range.</p>
        ))}
      <form
        className="bag-form"
        aria-label="Export numeric slice"
        onSubmit={(event) => {
          event.preventDefault();
          exportSlice.mutate({
            field: field.trim(),
            format: sliceFormat,
            start_ns: sliceStart || effectiveStart,
            end_ns: sliceEnd || effectiveEnd,
          });
        }}
      >
        <label className="bag-field">
          Slice start (ns)
          <input
            value={sliceStart}
            placeholder={effectiveStart}
            onChange={(event) => setSliceStart(event.target.value)}
            inputMode="numeric"
            pattern="[0-9]{1,19}"
          />
        </label>
        <label className="bag-field">
          Slice end (ns, exclusive)
          <input
            value={sliceEnd}
            placeholder={effectiveEnd}
            onChange={(event) => setSliceEnd(event.target.value)}
            inputMode="numeric"
            pattern="[0-9]{1,19}"
          />
        </label>
        <label className="bag-field">
          Slice format
          <select
            value={sliceFormat}
            onChange={(event) =>
              setSliceFormat(
                event.target.value === "parquet" ? "parquet" : "csv",
              )
            }
          >
            <option value="csv">CSV</option>
            <option value="parquet">Parquet</option>
          </select>
        </label>
        <button
          type="submit"
          className="button"
          disabled={!field.trim() || exportSlice.isPending}
        >
          Export numeric slice
        </button>
      </form>
      {exportSlice.isPending && <p role="status">Preparing numeric slice…</p>}
      {exportSlice.isError && <p role="alert">{exportSlice.error.message}</p>}
      <div className="bag-actions">
        <label className="bag-field">
          Fields expected to vary
          <input
            value={variationFields}
            onChange={(event) => setVariationFields(event.target.value)}
            placeholder="/encoder:position"
          />
        </label>
        <button
          type="button"
          className="button"
          disabled={analyze.isPending}
          onClick={() => analyze.mutate()}
        >
          Analyze findings
        </button>
        <label className="bag-field">
          Report format
          <select
            value={reportFormat}
            onChange={(event) =>
              setReportFormat(event.currentTarget.value as ReportFormat)
            }
          >
            {Object.entries(REPORT_FORMATS).map(([format, name]) => (
              <option key={format} value={format}>
                {name}
              </option>
            ))}
          </select>
        </label>
        <button
          type="button"
          className="button"
          disabled={exportReport.isPending}
          onClick={() => exportReport.mutate(reportFormat)}
        >
          Export offline {REPORT_FORMATS[reportFormat]}
        </button>
      </div>
      {exportReport.isPending && <p role="status">Preparing report…</p>}
      {exportReport.isError && <p role="alert">{exportReport.error.message}</p>}
      {analyze.isError && <p role="alert">Could not analyze this bag.</p>}
      {analyze.data &&
        (analyze.data.length ? (
          <ul aria-label="Bag findings">
            {analyze.data.map((item) => {
              const target = item.timeline?.topic;
              const window =
                item.timeline && evidenceWindow(bag, item.timeline);
              return (
                <li key={item.id}>
                  <strong>{item.rule_id}</strong> {item.summary}{" "}
                  {target && window && recordedTopics.has(target) && (
                    <button
                      type="button"
                      className="text-button"
                      aria-label={`Show on timeline for ${target} · ${item.rule_id}`}
                      onClick={() => focusTimeline(target, window, "finding")}
                    >
                      Show on timeline
                    </button>
                  )}
                </li>
              );
            })}
          </ul>
        ) : (
          <p>No findings from the implemented bag rules.</p>
        ))}
    </section>
  );
}

export default function BagsView() {
  const queryClient = useQueryClient();
  const [path, setPath] = useState("");
  const [job, setJob] = useState("");
  const [selection, setSelection] = useState("");
  const listed = useQuery({
    queryKey: ["bags"],
    queryFn: () => readApi(api.GET("/api/v1/bags")),
    retry: false,
  });
  const index = useMutation({
    mutationFn: () =>
      readApi(api.POST("/api/v1/bags", { body: { path: path.trim() } })),
    onSuccess: (work) => setJob(work.id),
  });
  const status = useQuery({
    queryKey: ["bag-job", job],
    enabled: !!job,
    queryFn: () =>
      readApi(
        api.GET("/api/v1/jobs/{job_id}", { params: { path: { job_id: job } } }),
      ),
    refetchInterval: (query) =>
      query.state.data &&
      ["complete", "failed", "cancelled"].includes(query.state.data.state)
        ? false
        : 700,
  });
  const active =
    status.data &&
    ["queued", "reading", "finalizing"].includes(status.data.state);
  useEffect(() => {
    if (status.data?.state === "complete")
      void queryClient.invalidateQueries({ queryKey: ["bags"] });
  }, [status.data, queryClient]);
  const cancel = useMutation({
    mutationFn: () =>
      readApi(
        api.POST("/api/v1/jobs/{job_id}/cancel", {
          params: { path: { job_id: job } },
        }),
      ),
  });
  const selected =
    listed.data?.find(({ id }) => id === (selection || status.data?.bag_id)) ??
    listed.data?.[0];
  if (listed.isError)
    return (
      <section className="panel bag-details">
        <h2>Bag analysis unavailable</h2>
        <p>
          Start the server with <code>--bag-root</code> pointing to your
          recordings directory.
        </p>
      </section>
    );
  return (
    <>
      <section className="panel bag-details">
        <h2>Index a recording</h2>
        <form
          className="bag-form"
          onSubmit={(event) => {
            event.preventDefault();
            index.mutate();
          }}
        >
          <label className="bag-field">
            Path within the configured bag root
            <input
              required
              value={path}
              placeholder="session.mcap"
              onChange={(event) => setPath(event.target.value)}
            />
          </label>
          <button
            className="button button-primary"
            disabled={index.isPending || !!active}
            type="submit"
          >
            Index recording
          </button>
        </form>
        {index.isError && (
          <p role="alert">
            Could not start indexing. Check the relative path and file format.
          </p>
        )}
        {status.data && (
          <p role="status">
            {status.data.state} · {status.data.messages} messages{" "}
            {status.data.problem ?? ""}
          </p>
        )}
        {active && (
          <button
            type="button"
            className="button"
            disabled={cancel.isPending}
            onClick={() => cancel.mutate()}
          >
            Cancel indexing
          </button>
        )}
        {listed.data && listed.data.length > 0 && (
          <label className="bag-field">
            Indexed recording
            <select
              value={selected?.id ?? ""}
              onChange={(event) => setSelection(event.target.value)}
            >
              {listed.data.map(({ id, label }) => (
                <option key={id} value={id}>
                  {label}
                </option>
              ))}
            </select>
          </label>
        )}
        {listed.isPending && <p role="status">Loading recorded bags…</p>}
      </section>
      {selected && <SelectedBag key={selected.id} bag={selected} />}
      {selected && listed.data && listed.data.length > 1 && (
        <BagComparison
          key={selected.id + "-comparison"}
          baseline={selected}
          recordings={listed.data}
        />
      )}
    </>
  );
}
