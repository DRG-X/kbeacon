import { expect, test } from "@playwright/test";

test("renders and inspects a decimated series from 100,000 recorded samples", async ({
  page,
}) => {
  test.skip(
    process.env.ROSLENS_BAG_VOLUME !== "1",
    "Requires the dense bag fixture",
  );
  test.setTimeout(45_000);
  await page.goto("/");
  await page
    .getByRole("navigation")
    .getByRole("button", { name: "Bags", exact: true })
    .click();
  await page
    .getByLabel("Path within the configured bag root")
    .fill("dense-plot.mcap");
  await page.getByRole("button", { name: "Index recording" }).click();
  await expect(
    page.getByRole("table", { name: "Recorded topics" }).getByRole("cell", {
      name: "100000",
      exact: true,
    }),
  ).toBeVisible({ timeout: 20_000 });

  await page.getByLabel("Numeric field", { exact: true }).fill("/wave:data");
  const reply = page.waitForResponse((response) =>
    new URL(response.url()).pathname.endsWith("/series"),
  );
  await page.getByRole("button", { name: "Plot field" }).click();
  const response = await reply;
  expect(response.ok()).toBe(true);
  const points = await response.json();
  expect(points).toHaveLength(2000);
  expect(points).toContainEqual({
    timestamp_ns: "1700000050001000000",
    value: -1e308,
  });
  expect(points).toContainEqual({
    timestamp_ns: "1700000050002000000",
    value: 1e308,
  });
  const chart = page.getByRole("img", {
    name: "Numeric field series with 2000 sampled points",
  });
  await expect(chart).toBeVisible();
  await expect
    .poll(() =>
      chart.evaluate((canvas) => {
        const pixels = canvas
          .getContext("2d")
          .getImageData(0, 0, canvas.width, canvas.height).data;
        return pixels.some((value, channel) => channel % 4 === 3 && value > 0);
      }),
    )
    .toBe(true);

  const cursor = page.getByRole("slider", {
    name: "Inspect sampled value",
    exact: true,
  });
  await cursor.focus();
  await cursor.evaluate((input) => {
    const previous = input.getAttribute("aria-valuetext");
    window.plotInteractionMs = new Promise((resolve) => {
      input.addEventListener(
        "input",
        (event) => {
          const observer = new MutationObserver(() => {
            if (input.getAttribute("aria-valuetext") !== previous) {
              observer.disconnect();
              requestAnimationFrame(() =>
                resolve(performance.now() - event.timeStamp),
              );
            }
          });
          observer.observe(input, { attributes: true });
        },
        { capture: true, once: true },
      );
    });
  });
  await cursor.press("End");
  await expect(cursor).toHaveValue("1999");
  const interactionMs = await page.evaluate(() => window.plotInteractionMs);
  console.log("Dense bag keyboard inspection (ms)", interactionMs.toFixed(1));
  expect(interactionMs).toBeLessThanOrEqual(100);
  await chart.hover({ position: { x: 15, y: 30 } });
  await expect(cursor).toHaveValue("0");
});
