import { spawn, spawnSync } from "node:child_process";
import { once } from "node:events";
import { copyFile, mkdir, mkdtemp, rm, writeFile } from "node:fs/promises";
import { join, resolve } from "node:path";
import { setTimeout as wait } from "node:timers/promises";
import { fileURLToPath } from "node:url";
import { chromium, expect } from "@playwright/test";

const root = fileURLToPath(new URL("../../..", import.meta.url));
const port = process.env.ROSLENS_DASHBOARD_TEST_PORT ?? "38174";
if (!/^\d{1,5}$/.test(port) || Number(port) < 1 || Number(port) > 65535) {
  throw new Error("Choose a valid loopback port for the fixture server");
}
const origin = `http://127.0.0.1:${port}`;
const output = resolve(
  process.argv[2] ?? join(root, "docs/launch-assets/fixture-walkthrough.webm"),
);
const scratchRoot = resolve(
  process.env.ROSLENS_RECORDING_SCRATCH ?? join(root, "artifacts"),
);
const viewport = { width: 1440, height: 900 };
const frames = [];
const captions = [];
const external = [];
const pageErrors = [];

async function record(context) {
  await context.route("**/*", (route) => {
    const url = new URL(route.request().url());
    if (url.origin === origin) return route.continue();
    external.push(url.origin);
    return route.abort();
  });
  const page = await context.newPage();
  page.on("pageerror", (error) => pageErrors.push(error.message));
  await page.goto(origin);
  await expect(page.getByRole("heading", { name: "Overview" })).toBeVisible();
  await page.evaluate(() => document.fonts.ready);

  const firstFrame = await page.screenshot({ type: "jpeg", quality: 92 });
  frames.push({ data: firstFrame, time: performance.now() });
  const session = await context.newCDPSession(page);
  session.on("Page.screencastFrame", ({ data, sessionId }) => {
    frames.push({ data: Buffer.from(data, "base64"), time: performance.now() });
    void session.send("Page.screencastFrameAck", { sessionId }).catch(() => {});
  });
  await session.send("Page.startScreencast", { format: "jpeg", quality: 92 });

  const caption = async (text, duration) => {
    captions.push({ text, start: performance.now(), duration });
    // Each caption stays on screen long enough to read during playback.
    await wait(duration);
  };
  const navigate = (name) =>
    page
      .getByRole("navigation")
      .getByRole("button", { name, exact: true })
      .click();

  await caption("A recorded ROS 2 Jazzy fixture using Fast DDS.", 3200);
  await navigate("Graph");
  const topic = page.locator(".react-flow__node").getByText("/fixture_qos", {
    exact: true,
  });
  await expect(topic).toBeVisible();
  await caption("Find /fixture_qos in the observed graph.", 2800);
  await topic.click();
  await expect(
    page.getByRole("heading", { name: "Pairwise reliability" }),
  ).toBeVisible();
  await expect(page.getByText("incompatible", { exact: true })).toBeVisible();
  await expect(page.getByText(/pub · best effort/i)).toBeVisible();
  await expect(page.getByText(/sub · reliable/i)).toBeVisible();
  await page.getByRole("button", { name: "Fit View" }).click();
  await caption(
    "The publisher offers Best Effort. The subscriber requests Reliable.",
    5000,
  );
  await page.getByRole("button", { name: "Close inspector" }).click();
  await navigate("Findings");
  const findings = page.getByRole("table", { name: "ROS findings" });
  const match = findings.getByRole("row").filter({ hasText: "QOS-001" });
  await match.getByRole("button").click();
  await expect(
    page.getByRole("button", { name: "Explain", exact: true }),
  ).toBeVisible();
  await caption(
    "QOS-001 records the incompatible pair and its endpoint evidence.",
    3600,
  );
  await page.getByRole("button", { name: "Explain", exact: true }).click();
  const explanation = page
    .getByRole("status")
    .filter({ hasText: "Local rule explanation" });
  await explanation.scrollIntoViewIfNeeded();
  await expect(explanation).toBeInViewport({ ratio: 0.9 });
  await caption("The built-in rule explanation works offline.", 4200);
  await session.send("Page.stopScreencast");
}

function timestamp(ms) {
  const value = new Date(Math.round(ms)).toISOString();
  return value.slice(11, 23).replace(".", ",");
}

async function encode(scratch) {
  const start = frames[0].time;
  const end = performance.now();
  const filenames = frames.map((_, index) => `frame-${index}.jpg`);
  await Promise.all(
    frames.map(({ data }, index) =>
      writeFile(join(scratch, filenames[index]), data),
    ),
  );
  const playlist = frames.map(({ time }, index) => {
    const next = frames[index + 1]?.time ?? end;
    const duration = Math.max(0.001, (next - time) / 1000).toFixed(4);
    return `file '${filenames[index]}'\nduration ${duration}`;
  });
  playlist.push(`file '${filenames.at(-1)}'`);
  await writeFile(join(scratch, "frames.txt"), playlist.join("\n") + "\n");
  const subtitles = captions.map(({ text, start: at, duration }, index) => {
    const time = `${timestamp(at - start)} --> ${timestamp(at + duration - start)}`;
    return `${index + 1}\n${time}\n${text}\n`;
  });
  await writeFile(join(scratch, "captions.srt"), subtitles.join("\n"));
  const result = spawnSync(
    "ffmpeg",
    [
      "-hide_banner",
      "-loglevel",
      "error",
      "-f",
      "concat",
      "-safe",
      "1",
      "-i",
      "frames.txt",
      "-vf",
      "fps=15,pad=iw:ih+78:0:0:0x12181f,subtitles=captions.srt:force_style='FontSize=15,MarginV=7',format=yuv420p",
      "-c:v",
      "libvpx-vp9",
      "-crf",
      "29",
      "-cpu-used",
      "4",
      "-b:v",
      "0",
      "-threads",
      "2",
      "-an",
      "demo.webm",
    ],
    { cwd: scratch, stdio: "inherit" },
  );
  if (result.error) throw result.error;
  if (result.status !== 0)
    throw new Error(`FFmpeg exited with ${result.status}`);
  await copyFile(join(scratch, "demo.webm"), output);
}

async function ready(server) {
  for (let attempt = 0; attempt < 100; attempt++) {
    if (server.exitCode !== null)
      throw new Error("Fixture server exited before readiness");
    const response = await fetch(`${origin}/api/v1/health`, {
      signal: AbortSignal.timeout(500),
    }).catch(() => null);
    if (response?.ok) return;
    await wait(100);
  }
  throw new Error("Fixture server did not become ready");
}

await mkdir(scratchRoot, { recursive: true });
const scratch = await mkdtemp(join(scratchRoot, "launch-demo-"));
const fixture = spawn(
  "uv",
  [
    "run",
    "--offline",
    "--locked",
    "python",
    "packages/web/tests/fixture_server.py",
  ],
  {
    cwd: root,
    env: { ...process.env, ROSLENS_DASHBOARD_TEST_PORT: port },
    stdio: "inherit",
  },
);
const fixtureExit = once(fixture, "close");
try {
  await Promise.race([
    ready(fixture),
    fixtureExit.then(() => {
      throw new Error("Fixture server stopped before recording");
    }),
  ]);
  const browser = await chromium.launch({
    executablePath: process.env.ROSLENS_CHROMIUM,
    chromiumSandbox: true,
  });
  try {
    const context = await browser.newContext({
      viewport,
      serviceWorkers: "block",
    });
    await record(context);
  } finally {
    await browser.close();
  }
  expect(external).toEqual([]);
  expect(pageErrors).toEqual([]);
  expect(frames.length).toBeGreaterThan(captions.length);
  await encode(scratch);
  console.log(
    `Recorded ${frames.length} frames with zero external browser requests.`,
  );
  console.log(output);
} finally {
  fixture.kill();
  try {
    await fixtureExit;
  } finally {
    await rm(scratch, { recursive: true, force: true });
  }
}
