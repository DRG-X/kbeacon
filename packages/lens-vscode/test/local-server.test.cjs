const assert = require("node:assert/strict");
const { once } = require("node:events");
const { existsSync, mkdtempSync, rmSync } = require("node:fs");
const { createServer } = require("node:http");
const os = require("node:os");
const path = require("node:path");
const test = require("node:test");
const { setTimeout: pause } = require("node:timers/promises");
const {
  LocalServer,
} = require("../dist/packages/lens-vscode/src/local-server.js");

test("leaves an occupied loopback endpoint alone", async (t) => {
  const listener = createServer((_request, response) =>
    response.end("existing"),
  );
  listener.listen(0, "127.0.0.1");
  await once(listener, "listening");
  t.after(() => listener.close());
  const origin = new URL(`http://127.0.0.1:${listener.address().port}`);
  const scratch = mkdtempSync(path.join(os.tmpdir(), "roslens-server-test-"));
  t.after(() => rmSync(scratch, { recursive: true, force: true }));
  const storage = path.join(scratch, "unused");
  const server = new LocalServer();
  await server.start(origin, "lens", storage, undefined, () => true);
  server.stopUnless();
  assert.equal(existsSync(storage), false);
  assert.equal(await (await fetch(origin)).text(), "existing");
});

test(
  "starts a real local server, configures the workspace and stops its process",
  { skip: !process.env.ROSLENS_TEST_EXECUTABLE },
  async (t) => {
    const listener = createServer();
    listener.listen(0, "127.0.0.1");
    await once(listener, "listening");
    const port = listener.address().port;
    await new Promise((resolve) => listener.close(resolve));
    const scratch = mkdtempSync(path.join(os.tmpdir(), "roslens-server-test-"));
    t.after(() => rmSync(scratch, { recursive: true, force: true }));
    const origin = new URL(`http://127.0.0.1:${port}`);
    const server = new LocalServer();
    t.after(() => server.stopUnless());
    const workspace = path.resolve(__dirname, "../../../fixtures/ws_faults");
    await server.start(
      origin,
      process.env.ROSLENS_TEST_EXECUTABLE,
      scratch,
      workspace,
      () => true,
    );
    const response = await fetch(new URL("/api/v1/workspace", origin));
    assert.equal(response.status, 200);
    assert.equal((await response.json()).label, "ws_faults");
    assert.ok(existsSync(path.join(scratch, `history-${port}.sqlite3`)));
    server.stopUnless();
    const health = new URL("/api/v1/health", origin);
    const deadline = Date.now() + 4000;
    while (Date.now() < deadline) {
      const response = await fetch(health, {
        signal: AbortSignal.timeout(1000),
      }).catch(() => null);
      if (!response) return;
      await response.body.cancel();
      await pause(50);
    }
    assert.fail("The managed server was still listening after shutdown");
  },
);
