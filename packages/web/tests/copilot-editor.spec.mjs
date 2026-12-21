import { execFileSync } from "node:child_process";
import { readFile } from "node:fs/promises";
import { expect, test } from "@playwright/test";

const assets = new URL("../../lens-vscode/dist/copilot/", import.meta.url);
const path = "/__editor_copilot/";

test.beforeAll(() => {
  execFileSync("npm", ["run", "build:editor-copilot"], {
    cwd: new URL("..", import.meta.url),
  });
});

test("bundled editor Copilot renders local evidence through its host under CSP", async ({
  page,
  baseURL,
}, testInfo) => {
  const origin = new URL(baseURL).origin;
  const external = [];
  const errors = [];
  page.on("pageerror", (error) => errors.push(error.message));
  await page.route("**/*", async (route) => {
    const requested = new URL(route.request().url());
    if (requested.origin !== origin) {
      external.push(requested.href);
      await route.abort();
      return;
    }
    const file = requested.pathname.slice(path.length);
    if (requested.pathname === path) {
      await route.fulfill({
        contentType: "text/html",
        headers: {
          "Content-Security-Policy":
            "default-src 'none'; base-uri 'none'; form-action 'none'; style-src 'self'; script-src 'nonce-fixture'",
        },
        body: '<!doctype html><html lang="en"><meta charset="utf-8"><title>Local Copilot</title><link rel="stylesheet" href="copilot.css"><div id="root"></div><script nonce="fixture" src="copilot.js"></script></html>',
      });
    } else if (file === "copilot.js" || file === "copilot.css") {
      await route.fulfill({
        contentType: file.endsWith(".js") ? "text/javascript" : "text/css",
        body: await readFile(new URL(file, assets)),
      });
    } else await route.abort();
  });
  await page.addInitScript(() => {
    window.copilotRequests = [];
    window.acquireVsCodeApi = () => ({
      postMessage: (message) => window.copilotRequests.push(message),
    });
  });
  if (process.env.ROSLENS_AXE_PATH)
    await page.addInitScript({ path: process.env.ROSLENS_AXE_PATH });
  await page.setViewportSize({ width: 420, height: 640 });
  await page.goto(path);
  const ask = page.getByRole("button", { name: "Ask", exact: true });
  await expect(
    page.getByRole("heading", { name: "Local Copilot" }),
  ).toBeVisible();
  await expect(ask).toBeDisabled();
  await expect(page.getByRole("status")).toContainText(
    "current ROS observation",
  );
  await expect
    .poll(() => page.evaluate(() => window.copilotRequests))
    .toEqual([{ type: "ready" }]);
  await page.evaluate(() =>
    window.postMessage({ type: "availability", available: true }, "*"),
  );
  await expect(ask).toBeEnabled();
  await expect(page.getByLabel("Include workspace notes")).toHaveCount(0);
  await page.getByLabel("Ask about the observed graph").fill("Explain QOS-001");
  await ask.click();
  await expect
    .poll(() => page.evaluate(() => window.copilotRequests.at(-1)))
    .toEqual({
      type: "ask",
      id: expect.stringMatching(/^[0-9a-f-]{36}$/),
      question: "Explain QOS-001",
    });
  await page.evaluate(() => {
    const { id } = window.copilotRequests.at(-1);
    window.postMessage({ type: "error", id: "unrelated" }, "*");
    window.postMessage(
      {
        type: "answer",
        id,
        result: {
          answer:
            'Incompatible reliability <img src="https://example.invalid/">',
          sections: [
            {
              finding_id: "test",
              rule_id: "QOS-001",
              title: "Mismatch",
              summary: "Reliable and best effort",
            },
          ],
          evidence: [{ id: "sample", kind: "table" }],
          suggested_fixes: [{ id: "fix", title: "Align QoS" }],
          workspace_notes: "Unsolicited notes",
        },
      },
      "*",
    );
  });
  await expect(
    page.getByRole("heading", { name: "QOS-001 · Mismatch" }),
  ).toBeVisible();
  await expect(page.getByText(/Incompatible reliability <img/)).toBeVisible();
  await expect(page.getByRole("img")).toHaveCount(0);
  await expect(page.getByText("Unsolicited notes")).toHaveCount(0);
  await page.getByText("Evidence references (1)").click();
  await expect(page.getByText("sample", { exact: true })).toBeVisible();
  await page.getByText("Suggested fixes", { exact: true }).click();
  await expect(page.getByText("Align QoS", { exact: true })).toBeVisible();
  expect(errors).toEqual([]);
  expect(external).toEqual([]);
  if (process.env.ROSLENS_AXE_PATH)
    expect(
      await page.evaluate(async () => (await window.axe.run()).violations),
    ).toEqual([]);
  await page.screenshot({ path: testInfo.outputPath("editor-copilot.png") });
});
