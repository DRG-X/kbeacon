import { useState, type RefObject } from "react";
import {
  clearCounters,
  consent,
  counter,
  setConsent,
} from "./local-diagnostics";

type Source = "live" | "recording" | "workspace";
const commands: Record<Source, string> = {
  live: "lens up --open",
  recording: "lens server --bag-root /path/to/recordings --open",
  workspace: "lens server --workspace-root /path/to/workspace --open",
};

export function LocalDiagnosticsSettings() {
  const [usage, setUsage] = useState(() => consent("usage"));
  const [crashes, setCrashes] = useState(() => consent("crashes"));
  const [cleared, setCleared] = useState(false);

  return (
    <>
      <p>Keep optional diagnostic counts in this browser.</p>
      <div className="settings-copy">
        <label>
          <input
            type="checkbox"
            checked={usage}
            onChange={(event) => {
              setConsent("usage", event.target.checked);
              setUsage(consent("usage"));
              setCleared(false);
            }}
          />{" "}
          Count source checks and Doctor runs
        </label>
      </div>
      <div className="settings-copy">
        <label>
          <input
            type="checkbox"
            checked={crashes}
            onChange={(event) => {
              setConsent("crashes", event.target.checked);
              setCrashes(consent("crashes"));
              setCleared(false);
            }}
          />{" "}
          Count browser errors and unhandled rejections
        </label>
      </div>
      <p>
        Source checks {counter("source_check")} · Doctor runs{" "}
        {counter("doctor_run")} · Browser errors {counter("browser_error")} ·
        Unhandled rejections {counter("unhandled_rejection")}
      </p>
      <button
        type="button"
        className="button"
        onClick={() => {
          const usageCleared = clearCounters("usage");
          const crashesCleared = clearCounters("crashes");
          setCleared(usageCleared && crashesCleared);
        }}
      >
        Clear local counts
      </button>
      {cleared && <span role="status"> Local counts cleared.</span>}
    </>
  );
}

export function SetupWizard({
  dialog,
  checkSource,
  onFinish,
}: {
  dialog: RefObject<HTMLDialogElement>;
  checkSource: () => Promise<boolean>;
  onFinish: () => void;
}) {
  const [step, setStep] = useState(0);
  const [source, setSource] = useState<Source>("live");
  const [sourceStatus, setSourceStatus] = useState("");

  return (
    <dialog
      className="copilot-dialog"
      ref={dialog}
      aria-labelledby="setup-title"
    >
      <div className="copilot-header">
        <h2 id="setup-title">First-run setup</h2>
        <button
          type="button"
          className="button"
          onClick={() => dialog.current?.close()}
        >
          Close
        </button>
      </div>
      <div className="setup-content">
        {step === 0 && (
          <fieldset>
            <legend>Choose what to inspect</legend>
            {(
              [
                ["live", "Live ROS graph"],
                ["recording", "Saved recording"],
                ["workspace", "Source workspace"],
              ] as const
            ).map(([value, label]) => (
              <label className="settings-copy" key={value}>
                <input
                  name="setup-source"
                  type="radio"
                  value={value}
                  checked={source === value}
                  onChange={() => setSource(value)}
                />
                {label}
              </label>
            ))}
          </fieldset>
        )}
        {step === 1 && (
          <>
            <h3>Connect your source</h3>
            <p>
              {source === "live"
                ? "Source your ROS 2 environment and use the same domain and middleware as the running nodes."
                : "Start RosLens with the folder you want to inspect and replace the example path."}
            </p>
            <pre>
              <code>{commands[source]}</code>
            </pre>
            {source === "live" && (
              <>
                <button
                  className="button"
                  type="button"
                  onClick={async () => {
                    setSourceStatus("Checking the local server…");
                    setSourceStatus(
                      (await checkSource())
                        ? "ROS graph found."
                        : "No nodes observed. Check your domain and middleware, then retry.",
                    );
                  }}
                >
                  Check source
                </button>
                {sourceStatus && <p role="status">{sourceStatus}</p>}
              </>
            )}
          </>
        )}
        {step === 2 && (
          <>
            <h3>Privacy choices</h3>
            <LocalDiagnosticsSettings />
          </>
        )}
        <div className="inspect-actions">
          {step > 0 && (
            <button
              className="button"
              type="button"
              onClick={() => setStep(step - 1)}
            >
              Back
            </button>
          )}
          <button
            className="button button-primary"
            type="button"
            onClick={() => {
              if (step === 2) {
                dialog.current?.close();
                setStep(0);
                setSourceStatus("");
                onFinish();
              } else {
                setStep(step + 1);
              }
            }}
          >
            {step === 2 ? "Finish setup" : "Continue"}
          </button>
        </div>
      </div>
    </dialog>
  );
}
