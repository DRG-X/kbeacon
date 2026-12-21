import { defineConfig } from "@playwright/test";

const port = process.env.ROSLENS_DASHBOARD_TEST_PORT ?? "38173";
const baseURL = "http://127.0.0.1:" + port;
const executablePath = process.env.ROSLENS_CHROMIUM;

export default defineConfig({
  testDir: "./tests",
  workers: 1,
  reporter: "line",
  use: {
    baseURL,
    viewport: { width: 1440, height: 900 },
    launchOptions: {
      executablePath,
      chromiumSandbox: true,
    },
  },
  webServer: {
    command:
      "uv run --locked --directory ../.. python packages/web/tests/fixture_server.py",
    env: { ROSLENS_DASHBOARD_TEST_PORT: port },
    url: baseURL + "/api/v1/health",
  },
});
