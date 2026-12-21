import { expect, test } from "@playwright/test";

test("asks a local recording and focuses a nanosecond-exact timeline range", async ({
  page,
  context,
  baseURL,
}) => {
  const external = [];
  const errors = [];
  page.on("pageerror", (error) => errors.push(error.message));
  await context.route("**/*", (route) => {
    const url = new URL(route.request().url());
    if (url.origin === baseURL) return route.continue();
    external.push(url.origin);
    return route.abort();
  });

  await page.goto("/");
  await page
    .getByRole("navigation")
    .getByRole("button", { name: "Bags", exact: true })
    .click();
  await page
    .getByLabel("Path within the configured bag root")
    .fill("sample.mcap");
  await page.getByRole("button", { name: "Index recording" }).click();
  await expect(
    page.getByRole("heading", { name: "sample.mcap", exact: true }),
  ).toBeVisible();
  await expect(page.getByLabel("Timeline topic")).toHaveValue("/reading");

  const questions = page.getByRole("region", { name: "Recording questions" });
  await questions
    .getByLabel("Ask about this recording")
    .fill("When was the first /status message after 5 seconds?");
  await questions.getByRole("button", { name: "Ask", exact: true }).click();
  await expect(questions.getByRole("status")).toHaveText(
    "The first recorded /status message was at 6 s from the start.",
  );
  await questions.getByText("How I computed this", { exact: true }).click();
  await expect(questions.getByText("bag_query", { exact: true })).toBeVisible();

  const focused = page.waitForResponse((response) => {
    const url = new URL(response.url());
    return (
      url.pathname.endsWith("/timeline") && url.searchParams.has("start_ns")
    );
  });
  await questions
    .getByRole("button", { name: "Show evidence /status · 6 s" })
    .click();
  const response = await focused;
  const query = new URL(response.url()).searchParams;
  expect(response.ok()).toBe(true);
  expect(query.get("topic")).toBe("/status");
  expect(query.get("start_ns")).toBe("1700000006000000000");
  expect(query.get("end_ns")).toBe("1700000006000000001");
  await expect(
    page.getByRole("heading", { name: "Recording timeline" }),
  ).toBeFocused();
  await expect(
    page.getByRole("img", { name: "Message counts in 1 bins for /status" }),
  ).toBeVisible();
  await page.getByRole("button", { name: "Show full timeline" }).click();
  await expect(page.getByText("Filtered to the answer evidence")).toHaveCount(
    0,
  );
  const capture = process.env.ROSLENS_BAG_SCREENSHOT;
  if (capture) {
    await page.evaluate(() => document.fonts.ready);
    await page
      .getByRole("region", { name: "Indexed bag details" })
      .screenshot({ path: capture, animations: "disabled" });
  }

  await questions
    .getByLabel("Ask about this recording")
    .fill("Why did /status stop?");
  await questions.getByRole("button", { name: "Ask", exact: true }).click();
  await expect(questions.getByRole("status")).toHaveText(
    "I could not identify a supported bag measurement in the question.",
  );
  await expect(
    questions.getByRole("button", { name: /Show evidence/ }),
  ).toHaveCount(0);
  const axePath = process.env.ROSLENS_AXE_PATH;
  if (axePath) {
    await page.addScriptTag({ path: axePath });
    const violations = await page.evaluate(async () => {
      const result = await window.axe.run();
      return result.violations.map(({ id }) => id);
    });
    expect(violations).toEqual([]);
  }
  expect(external).toEqual([]);
  expect(errors).toEqual([]);
});
