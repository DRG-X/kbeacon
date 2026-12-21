const { chromium } = require("../../packages/web/node_modules/playwright");
const { setTimeout: delay } = require("node:timers/promises");

const [debugPort, fixtureName, operation] = process.argv.slice(2);
const endpoint = `http://127.0.0.1:${debugPort}`;

let browser;

async function approveGeneratedFixture() {
  for (let attempt = 0; attempt < 30; attempt++) {
    const ready = await fetch(`${endpoint}/json/version`, {
      signal: AbortSignal.timeout(1000),
    }).then(
      (response) => response.ok,
      () => false,
    );
    if (ready) {
      browser = await chromium.connectOverCDP(endpoint, {
        noDefaults: true,
        timeout: 5000,
      });
      break;
    }
    await delay(1000);
  }
  if (!browser)
    throw new Error("Disposable VS Code debugging window did not start.");

  const deadline = Date.now() + (operation ? 15000 : 300000);
  while (Date.now() < deadline) {
    for (const page of browser
      .contexts()
      .flatMap((context) => context.pages())) {
      if (!/^vscode-file:\/\/vscode-app\/.*\/workbench\.html/.test(page.url()))
        continue;
      const fixtureVisible = await page.evaluate(
        (name) =>
          document.title.toLowerCase().includes(name) ||
          document
            .querySelector(".explorer-folders-view")
            ?.innerText.toLowerCase()
            .includes(name),
        fixtureName,
      );
      if (!fixtureVisible) continue;

      if (operation) {
        await page.bringToFront();
        await page.keyboard.press("Control+Shift+p");
        const command = page.locator(".quick-input-widget input:visible");
        await command.fill(">Developer: Reload Window", { timeout: 3000 });
        await page.getByText("Developer: Reload Window", { exact: true }).click({
          timeout: 3000,
        });
        return;
      }

      // Only accept the folder-level prompt in this disposable window. Leave
      // the parent-folder checkbox and all other dialogs untouched.
      const dialog = page.locator(".monaco-dialog-box").filter({
        hasText: "Do you trust the authors of the files in this folder?",
      });
      const trustButton = dialog
        .locator(".dialog-buttons .monaco-button")
        .filter({
          hasText:
            /^(Yes, I trust the authors|Trust Folder & Continue)(\s*Trust folder and enable all features)?$/i,
        });
      if (await trustButton.isVisible()) {
        await trustButton.click({ timeout: 3000 });
        console.log(`Trusted only the generated folder ${fixtureName}.`);
      }
    }
    await delay(1000);
  }
  if (operation)
    throw new Error(
      "Could not select the generated VS Code workspace to reload.",
    );
}

approveGeneratedFixture()
  .finally(async () => {
    if (browser) await browser.close();
  })
  .catch((error) => {
    console.error(error);
    process.exitCode = 1;
  });
