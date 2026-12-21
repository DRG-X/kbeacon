import { useQuery } from "@tanstack/react-query";
import { useEffect, useRef, useState } from "react";
import { MessagesSquare } from "lucide-react";
import { api, readApi } from "./data";
import { CopilotForm } from "./copilot-form";

export function CopilotControl({
  source,
  available,
}: {
  source: string;
  available: boolean;
}) {
  const dialog = useRef<HTMLDialogElement>(null);
  const [opened, setOpened] = useState(false);
  const localDashboard = ["127.0.0.1", "localhost", "[::1]"].includes(
    window.location.hostname,
  );
  const meter = useQuery({
    queryKey: ["copilot-meter"],
    enabled: localDashboard && opened,
    queryFn: () => readApi(api.GET("/api/v1/ai/meter")),
    retry: false,
  });
  useEffect(() => {
    function shortcut(event: KeyboardEvent) {
      if (
        !available ||
        !(event.ctrlKey || event.metaKey) ||
        event.key.toLowerCase() !== "j"
      )
        return;
      event.preventDefault();
      if (dialog.current?.open) dialog.current.close();
      else {
        dialog.current?.showModal();
        setOpened(true);
      }
    }
    window.addEventListener("keydown", shortcut);
    return () => window.removeEventListener("keydown", shortcut);
  }, [available]);
  return (
    <>
      <button
        className="button"
        type="button"
        disabled={!available}
        onClick={() => {
          dialog.current?.showModal();
          setOpened(true);
        }}
        aria-keyshortcuts="Control+J"
      >
        <MessagesSquare size={16} aria-hidden="true" /> Copilot
      </button>
      <dialog
        ref={dialog}
        className="copilot-dialog"
        aria-labelledby="copilot-title"
      >
        <div className="copilot-header">
          <h2 id="copilot-title">{meter.data ? "Copilot" : "Local Copilot"}</h2>
          <button
            className="button"
            type="button"
            onClick={() => dialog.current?.close()}
          >
            Close
          </button>
        </div>
        {meter.data && (
          <p aria-live="polite">
            Session reserved: {meter.data.session_reserved_microusd} of{" "}
            {meter.data.session_cap_microusd} µUSD. Daily charges and
            reservations: {meter.data.daily_usage_microusd} of{" "}
            {meter.data.daily_cap_microusd} µUSD.
          </p>
        )}
        <CopilotForm
          key={source}
          investigationAvailable
          workspaceNotesAvailable={localDashboard}
          providerAvailable={!!meter.data}
          request={async (
            question,
            workspaceNotes,
            useProvider,
            investigation,
          ) => {
            try {
              return await readApi(
                api.POST("/api/v1/ai/answer", {
                  signal: investigation ?? null,
                  body: {
                    mode: investigation ? "investigate" : "ask",
                    question,
                    source: source || null,
                    local_only: !useProvider,
                    workspace_notes: !useProvider && workspaceNotes,
                  },
                }),
              );
            } finally {
              if (useProvider) void meter.refetch();
            }
          }}
        />
      </dialog>
    </>
  );
}
