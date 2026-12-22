import { Documentation } from "./documentation";
import { useEffect, useRef, useState } from "react";
import { useMutation } from "@tanstack/react-query";
import type { CopilotResult } from "./copilot-contract";

export function CopilotForm({
  request,
  available = true,
  investigationAvailable = false,
  workspaceNotesAvailable = false,
  providerAvailable = false,
  resultHeading: Heading = "h3",
}: {
  request: (
    question: string,
    workspaceNotes: boolean,
    useProvider: boolean,
    investigation?: AbortSignal,
  ) => Promise<CopilotResult>;
  available?: boolean;
  investigationAvailable?: boolean;
  workspaceNotesAvailable?: boolean;
  providerAvailable?: boolean;
  resultHeading?: "h2" | "h3";
}) {
  const [question, setQuestion] = useState("");
  const [workspaceNotes, setWorkspaceNotes] = useState(false);
  const [useProvider, setUseProvider] = useState(false);
  const [investigate, setInvestigate] = useState(false);
  const [stopped, setStopped] = useState(false);
  const form = useRef<HTMLFormElement>(null);
  const active = useRef<AbortController>();
  useEffect(() => {
    const dialog = form.current?.closest("dialog");
    function stop() {
      if (active.current) {
        active.current.abort();
        setStopped(true);
      }
    }
    dialog?.addEventListener("close", stop);
    return () => {
      dialog?.removeEventListener("close", stop);
      active.current?.abort();
    };
  }, []);
  const usingProvider = providerAvailable && useProvider;
  const answer = useMutation({
    mutationFn: ({
      query,
      signal,
    }: {
      query: string;
      signal: AbortSignal | undefined;
    }) =>
      request(
        query,
        !usingProvider && workspaceNotesAvailable && workspaceNotes,
        usingProvider,
        signal,
      ),
    onSettled: () => {
      active.current = undefined;
    },
  });
  const result = answer.data;
  return (
    <>
      <form
        ref={form}
        className="bag-form"
        onSubmit={(event) => {
          event.preventDefault();
          if (available && !answer.isPending && question.trim()) {
            setStopped(false);
            active.current = investigate ? new AbortController() : undefined;
            answer.mutate({
              query: question.trim(),
              signal: active.current?.signal,
            });
          }
        }}
      >
        <label className="bag-field">
          Ask about the observed graph
          <textarea
            rows={3}
            maxLength={4000}
            required
            value={question}
            onChange={(event) => setQuestion(event.target.value)}
          />
        </label>
        {investigationAvailable && (
          <label>
            <input
              type="checkbox"
              checked={investigate}
              disabled={answer.isPending}
              onChange={(event) => {
                answer.reset();
                setStopped(false);
                setInvestigate(event.target.checked);
              }}
            />{" "}
            Investigate
          </label>
        )}
        {investigate && (
          <section aria-label="Investigation plan">
            <Heading>Investigation plan</Heading>
            <ol>
              <li>Find relevant diagnostics in the selected snapshot.</li>
              <li>Check the evidence with up to 12 read-only tool calls.</li>
              <li>Rank supported causes and flag gaps in the evidence.</li>
            </ol>
          </section>
        )}
        {providerAvailable && (
          <label>
            <input
              type="checkbox"
              checked={usingProvider}
              disabled={answer.isPending}
              onChange={(event) => setUseProvider(event.target.checked)}
            />{" "}
            Use Anthropic with terminal review
          </label>
        )}
        {workspaceNotesAvailable && (
          <label>
            <input
              type="checkbox"
              checked={!usingProvider && workspaceNotes}
              disabled={usingProvider}
              onChange={(event) => setWorkspaceNotes(event.target.checked)}
            />{" "}
            Include workspace notes
          </label>
        )}
        <button
          className="button button-primary"
          type="submit"
          disabled={!available || answer.isPending}
        >
          {answer.isPending && usingProvider
            ? "Check the server terminal…"
            : answer.isPending
              ? "Checking…"
              : investigate
                ? "Start investigation"
                : "Ask"}
        </button>
        {investigate && answer.isPending && (
          <button
            className="button"
            type="button"
            onClick={() => {
              active.current?.abort();
              setStopped(true);
            }}
          >
            Stop investigation
          </button>
        )}
      </form>
      {stopped && (
        <p role="status">
          Investigation stopped. A request already sent may still incur its
          reported cost.
        </p>
      )}
      {!stopped && answer.isError && (
        <p role="alert">Could not evaluate the observed evidence.</p>
      )}
      {!stopped && result && (
        <div className="copilot-result" aria-live="polite">
          {investigate && (
            <>
              <Heading>Investigation results</Heading>
              <p>
                {result.mode === "provider"
                  ? "Reviewed provider"
                  : "Local analysis"}{" "}
                · {result.tool_trace?.length ?? 0} of 12 tool calls
              </p>
              {!!result.tool_trace?.length && (
                <ol aria-label="Read results">
                  {result.tool_trace.map((step, index) => (
                    <li key={index}>
                      {
                        {
                          get_findings: "Read findings",
                          get_evidence: "Read evidence",
                          get_health: "Read health scores",
                          get_topic_stats: "Read topic statistics",
                          get_tf_tree: "Inspect transform links",
                          get_qos_report: "Compare endpoint policies",
                          kb_search: "Search the local guide",
                        }[step.name]
                      }
                      {step.error
                        ? {
                            invalid_cursor: " · Invalid page",
                            missing_finding: " · Finding unavailable",
                            missing_frame: " · No matching transform data",
                            missing_topic:
                              " · No unique topic with matching data",
                            missing_guide: " · No matching guide",
                          }[step.error]
                        : step.evidence_ids?.map((id) => (
                            <code key={id}> {id}</code>
                          ))}
                    </li>
                  ))}
                </ol>
              )}
              {!!result.sections?.length && <Heading>Ranked causes</Heading>}
            </>
          )}
          {(!investigate || !result.sections?.length) && <p>{result.answer}</p>}
          {result.fallback_reason === "provider_error" && (
            <p>
              Provider request failed. Check the configured destination, API key
              and account limits. Local evidence follows.
            </p>
          )}
          {result.fallback_reason === "budget" && (
            <p>
              The provider budget cannot cover this request. Local evidence
              follows.
            </p>
          )}
          {result.fallback_reason === "review_denied" && (
            <p>Terminal approval was unavailable. Local evidence follows.</p>
          )}
          {!!result.usage?.provider_calls && (
            <p>
              Reported provider cost: {result.usage.cost_microusd} µUSD across{" "}
              {result.usage.provider_calls} request(s).
              {!!result.usage.unmetered_provider_calls &&
                " Some requests have no reported usage."}
            </p>
          )}
          {result.sections?.map((item, rank) => (
            <section key={item.finding_id}>
              <Heading>
                {investigate && `${rank + 1}. `}
                {item.rule_id} · {item.title}
              </Heading>
              <p>{item.summary}</p>
            </section>
          ))}
          {result.references?.map((ref) => (
            <Documentation key={ref.id} reference={ref} />
          ))}
          {workspaceNotesAvailable && result.workspace_notes && (
            <details>
              <summary>Workspace notes</summary>
              <pre className="copilot-notes" tabIndex={0}>
                {result.workspace_notes}
              </pre>
            </details>
          )}
          {!!result.unknowns?.length && (
            <ul>
              {result.unknowns.map((item) => (
                <li key={item}>{item}</li>
              ))}
            </ul>
          )}
          {!!result.evidence?.length && (
            <details>
              <summary>Evidence references ({result.evidence.length})</summary>
              <ul>
                {result.evidence.map((item) => (
                  <li key={item.id}>
                    {item.kind} · <code>{item.id}</code>
                  </li>
                ))}
              </ul>
            </details>
          )}
          {!!result.suggested_fixes?.length && (
            <details>
              <summary>Suggested fixes</summary>
              <ul>
                {result.suggested_fixes.map((item) => (
                  <li key={item.id}>{item.title}</li>
                ))}
              </ul>
            </details>
          )}
        </div>
      )}
    </>
  );
}
