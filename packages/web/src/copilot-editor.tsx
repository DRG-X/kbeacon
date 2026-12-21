import { useEffect, useRef, useState } from "react";
import { createRoot } from "react-dom/client";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { CopilotForm } from "./copilot-form";
import type { CopilotResult, EditorCopilotMessage } from "./copilot-contract";
import "./copilot-editor.css";

declare function acquireVsCodeApi(): {
  postMessage: (message: unknown) => void;
};

const host = acquireVsCodeApi();

function EditorCopilot() {
  const [available, setAvailable] = useState(false);
  const pending = useRef<{
    id: string;
    timeout: number;
    resolve: (answer: CopilotResult) => void;
    reject: (error: Error) => void;
  }>();

  useEffect(() => {
    function receive(event: MessageEvent<EditorCopilotMessage>) {
      const message = event.data;
      if (!message || typeof message !== "object") return;
      if (
        message.type === "availability" &&
        typeof message.available === "boolean"
      ) {
        setAvailable(message.available);
        return;
      }
      const request = pending.current;
      if (!request || !("id" in message) || message.id !== request.id) return;
      window.clearTimeout(request.timeout);
      pending.current = undefined;
      if (message.type === "answer") request.resolve(message.result);
      else request.reject(new Error("Local Copilot could not answer"));
    }
    window.addEventListener("message", receive);
    host.postMessage({ type: "ready" });
    return () => {
      window.removeEventListener("message", receive);
      window.clearTimeout(pending.current?.timeout);
    };
  }, []);

  function request(question: string): Promise<CopilotResult> {
    return new Promise((resolve, reject) => {
      if (pending.current) {
        reject(new Error("Local Copilot is already checking evidence"));
        return;
      }
      const id = crypto.randomUUID();
      const timeout = window.setTimeout(() => {
        pending.current = undefined;
        reject(new Error("Local Copilot host did not respond"));
      }, 7000);
      pending.current = { id, timeout, resolve, reject };
      host.postMessage({ type: "ask", id, question });
    });
  }

  return (
    <main>
      <h1>Local Copilot</h1>
      {!available && (
        <p role="status">Waiting for a current ROS observation.</p>
      )}
      <CopilotForm request={request} available={available} resultHeading="h2" />
    </main>
  );
}

const root = document.getElementById("root");
if (!root) throw new Error("Copilot webview root is missing");
createRoot(root).render(
  <QueryClientProvider client={new QueryClient()}>
    <EditorCopilot />
  </QueryClientProvider>,
);
