import { readFileSync } from "node:fs";
import { defineConfig } from "vite";

const dependencies = [
  "react",
  "react-dom",
  "scheduler",
  "@tanstack/react-query",
  "@tanstack/query-core",
];

export default defineConfig({
  publicDir: false,
  define: { "process.env.NODE_ENV": '"production"' },
  plugins: [
    {
      name: "copilot-license-notices",
      generateBundle() {
        const notices = dependencies.map((name) => {
          const directory = new URL(`./node_modules/${name}/`, import.meta.url);
          const license = readFileSync(new URL("LICENSE", directory), "utf8");
          return `${name}\n\n${license.trim()}\n`;
        });
        this.emitFile({
          type: "asset",
          fileName: "THIRD_PARTY_NOTICES.txt",
          source: notices.join("\n"),
        });
      },
    },
  ],
  build: {
    outDir: "../lens-vscode/dist/copilot",
    emptyOutDir: true,
    lib: {
      entry: "src/copilot-editor.tsx",
      name: "ROSLensCopilot",
      formats: ["iife"],
      fileName: () => "copilot.js",
      cssFileName: "copilot",
    },
    rolldownOptions: {
      onwarn(warning, warn) {
        if (warning.code !== "MODULE_LEVEL_DIRECTIVE") warn(warning);
      },
    },
  },
});
