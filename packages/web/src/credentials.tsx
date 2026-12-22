import { useRef, useState } from "react";
import { useQuery } from "@tanstack/react-query";
import { api, readApi } from "./data";

export function ProviderSettings() {
  const { data, error } = useQuery({
    queryKey: ["local-plan"],
    queryFn: () => readApi(api.GET("/api/v1/settings/plan")),
    staleTime: Infinity,
  });
  const input = useRef<HTMLInputElement>(null);
  const [provider, setProvider] = useState<"anthropic" | "openai">("anthropic");
  const [status, setStatus] = useState("");
  const [busy, setBusy] = useState(false);
  async function update(remove: boolean) {
    if (!input.current || busy) return;
    const value = remove ? "" : input.current.value;
    input.current.value = "";
    if (!remove && !/^[!-~]{1,4096}$/.test(value)) {
      setStatus("Enter a key without spaces or control characters.");
      return;
    }
    setStatus("");
    setBusy(true);
    try {
      const response = await fetch("/api/v1/settings/credential/" + provider, {
        method: "POST",
        cache: "no-store",
        redirect: "error",
        mode: "same-origin",
        headers: {
          "Content-Type": "application/octet-stream",
          "X-Roslens-Remove": remove ? "yes" : "no",
        },
        body: value,
      });
      setStatus(
        response.ok
          ? remove
            ? "Removed from the OS keyring."
            : "Saved in the OS keyring. Provider access has not been tested."
          : "Could not update the OS keyring. Check the local keyring service and permission.",
      );
    } catch {
      setStatus("Could not reach the local server.");
    } finally {
      setBusy(false);
    }
  }
  return (
    <section className="panel">
      <header className="panel-heading">
        <h2>Plan: {data?.plan ?? "Free (local)"}</h2>
      </header>
      <div className="provider-settings">
        {data?.waitlist ? (
          <a href={data.waitlist} target="_blank" rel="noreferrer">
            Join the Pro waitlist
          </a>
        ) : (
          <span>Pro waitlist link unavailable on this server.</span>
        )}
        <p>
          Local explanations are the default. External requests require a
          reviewed provider configuration, terminal approval and a spend cap.
        </p>
        {error ? (
          <p role="alert">Could not load keyring settings.</p>
        ) : data?.keyring_enabled ? (
          <>
            <label>
              Provider{" "}
              <select
                disabled={busy}
                value={provider}
                onChange={(e) => {
                  setProvider(
                    e.target.value === "openai" ? "openai" : "anthropic",
                  );
                  setStatus("");
                  if (input.current) input.current.value = "";
                }}
              >
                <option value="anthropic">Anthropic</option>
                <option value="openai">OpenAI-compatible (experimental)</option>
              </select>
            </label>
            <label>
              API key{" "}
              <input
                type="password"
                autoComplete="off"
                spellCheck={false}
                ref={input}
                disabled={busy}
                maxLength={4096}
              />
            </label>
            <p>
              Saving replaces this provider’s key. Environment variables take
              precedence. Check the configured destination before approving any
              request.
            </p>
            <div>
              <button
                type="button"
                className="button"
                disabled={busy}
                onClick={() => void update(false)}
              >
                Save to OS keyring
              </button>{" "}
              <button
                type="button"
                className="button"
                disabled={busy}
                onClick={() => void update(true)}
              >
                Remove saved key
              </button>
            </div>
            <p role="status">{status}</p>
          </>
        ) : (
          <p>
            Use ANTHROPIC_API_KEY or OPENAI_API_KEY on the server. For key
            entry, install the Python keyring package and start a loopback
            server with ROSLENS_KEYRING=1.
          </p>
        )}
      </div>
    </section>
  );
}
