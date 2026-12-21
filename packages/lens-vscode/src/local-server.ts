import { spawn, type ChildProcess } from "node:child_process";
import { mkdir } from "node:fs/promises";
import { connect } from "node:net";
import path from "node:path";
import { setTimeout as pause } from "node:timers/promises";

function probe(
  host: string,
  port: number,
): Promise<"open" | "refused" | "unknown"> {
  return new Promise((resolve) => {
    const socket = connect({ host, port });
    socket.once("connect", () => {
      socket.destroy();
      resolve("open");
    });
    socket.once("error", (error: NodeJS.ErrnoException) => {
      resolve(error.code === "ECONNREFUSED" ? "refused" : "unknown");
    });
    socket.setTimeout(500, () => {
      socket.destroy();
      resolve("unknown");
    });
  });
}

export class LocalServer {
  private process: ChildProcess | undefined;
  private origin: string | undefined;

  stopUnless(origin?: string): void {
    if (origin && this.origin === origin) return;
    this.process?.kill("SIGTERM");
    this.process = undefined;
    this.origin = undefined;
  }

  async start(
    url: URL,
    executable: string,
    storage: string,
    workspace: string | undefined,
    isCurrent: () => boolean,
  ): Promise<void> {
    if (
      url.protocol !== "http:" ||
      !["localhost", "127.0.0.1", "[::1]"].includes(url.hostname) ||
      !url.port ||
      !path.isAbsolute(storage) ||
      (!path.isAbsolute(executable) && !/^[\w.-]+$/.test(executable))
    )
      return;
    this.stopUnless(url.origin);
    const host = url.hostname === "[::1]" ? "::1" : "127.0.0.1";
    const port = Number(url.port);
    if (
      port < 1024 ||
      (await probe(url.hostname === "localhost" ? "localhost" : host, port)) !==
        "refused"
    )
      return;
    if (!isCurrent()) return;
    await mkdir(storage, { recursive: true });
    if (!isCurrent()) return;
    if (!this.process) {
      const args = [
        "server",
        "--host",
        host,
        "--port",
        url.port,
        "--database",
        path.join(storage, `history-${url.port}.sqlite3`),
      ];
      if (workspace && path.isAbsolute(workspace))
        args.push("--workspace-root", workspace);
      const process = spawn(executable, args, {
        shell: false,
        windowsHide: true,
        stdio: "ignore",
      });
      this.process = process;
      this.origin = url.origin;
      const reset = () => {
        if (this.process !== process) return;
        this.process = undefined;
        this.origin = undefined;
      };
      process.once("error", reset);
      process.once("exit", reset);
    }
    const deadline = Date.now() + 6000;
    while (isCurrent() && this.process && Date.now() < deadline) {
      if ((await probe(host, port)) === "open") return;
      await pause(100);
    }
    if (isCurrent()) this.stopUnless();
  }
}
