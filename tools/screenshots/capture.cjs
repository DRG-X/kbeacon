// Start the repository's fixture_server.py with ROSLENS_CAPTURE=1 and
// ROSLENS_DASHBOARD_TEST_PORT=38180 after building packages/web.
// node tools/screenshots/capture.cjs OUTPUT_DIR
const { chromium } = require("../../packages/web/node_modules/playwright");
const fs = require("node:fs");
const dir = process.argv[2];
fs.mkdirSync(dir, { recursive: true });
const base = "http://127.0.0.1:38180";
(async () => {
  const browser = await chromium.launch({
    executablePath: process.env.ROSLENS_CHROMIUM,
    chromiumSandbox: true,
  });
  try {
    for (const theme of ["dark", "light"]) {
      const page = await browser.newPage({
        viewport: { width: 1440, height: 900 },
        deviceScaleFactor: 2,
        reducedMotion: "reduce",
        timezoneId: "UTC",
        locale: "en-US",
      });
      await page.addInitScript(
        (t) => localStorage.setItem("roslens-theme", t),
        theme,
      );
      const remote = [];
      await page.route("**/*", (r) => {
        if (new URL(r.request().url()).origin === base) return r.continue();
        remote.push(r.request().url());
        return r.abort();
      });
      const button = (name, p = page) =>
        p.getByRole("button", { name, exact: true });
      const go = (name) => button(name, page.getByRole("navigation")).click();
      const source = (name) => page.getByLabel("ROS source").selectOption(name);
      async function shot(name) {
        await page.evaluate(() => document.fonts.ready);
        await page.mouse.move(0, 0);
        await page.waitForTimeout(600);
        if (
          remote.length ||
          /\/(?:home|workspace|tmp|Users)\/|localhost|127\.0\.0\.1|[\w.-]+@[\w.-]+/.test(
            await page.locator("body").innerText(),
          )
        )
          throw Error("Review fixture privacy: " + name);
        await page.screenshot({
          path: dir + "/" + name + "-" + theme + ".png",
          animations: "disabled",
          caret: "hide",
        });
        console.log(name, theme);
      }
      await page.goto(base + "/?demo=1");
      if (process.env.ROSLENS_STORY === "1" && theme === "dark") {
        await button("Trace the graph").waitFor();
        await shot("tour");
        await button("Trace the graph").click();
        await page
          .locator(".react-flow__node")
          .getByText("/fixture_qos", { exact: true })
          .waitFor();
        await shot("trace");
        await button("Inspect evidence").click();
        await button("Compare healthy graph").waitFor();
        await shot("compare");
        await button("End tour").click();
        await go("Overview");
        await page
          .getByRole("region", { name: "Evidence chain" })
          .getByText(/Observation/)
          .click();
        const topic = page
          .locator(".react-flow__node")
          .getByText("/fixture_qos", { exact: true });
        await topic.click();
        await page
          .getByRole("heading", { name: "Pairwise reliability" })
          .waitFor();
        await page.getByText("incompatible", { exact: true }).waitFor();
        await shot("pair");
        await go("Overview");
      } else await button("End tour").click();
      await page.locator(".signal-rule").first().click();
      await shot("findings");
      await go("Overview");
      await button("Copilot").click();
      await page
        .getByLabel("Ask about the observed graph")
        .fill("Explain QOS-001 on /fixture_qos");
      await button("Ask").click();
      await page
        .getByRole("dialog")
        .getByRole("heading", { name: /QOS-001/ })
        .first()
        .waitFor();
      await shot("copilot");
      await page.keyboard.press("Escape");
      await source("healthy");
      await page.getByRole("heading", { name: "Overview" }).waitFor();
      await Promise.all([
        page.waitForResponse((r) => r.url().includes("/doctor") && r.ok()),
        button("Run Doctor").click(),
      ]);
      await shot("healthy");
      if (process.env.ROSLENS_STORY === "1") break;
      await source("nav2-simulation");
      await go("Graph");
      await page.getByRole("region", { name: "ROS graph" }).waitFor();
      await page.getByLabel("Focus topic").selectOption("/cmd_vel");
      await page.waitForTimeout(1200);
      await shot("graph");
      await go("TF");
      await page.getByText("base_link", { exact: true }).first().waitFor();
      await shot("tf");
      await go("Bags");
      await page
        .getByLabel("Path within the configured bag root")
        .fill("sample.mcap");
      await button("Index recording").click();
      await page.getByRole("heading", { name: "Recording timeline" }).waitFor();
      await shot("bags");
      await page.close();
    }
  } finally {
    await browser.close();
  }
})();
