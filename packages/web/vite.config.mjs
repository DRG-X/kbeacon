import { readFileSync } from "node:fs";
import { defineConfig } from "vite";

const contractUrl = new URL(
  "../../tools/contracts/generated/openapi.json",
  import.meta.url,
);
const { info } = JSON.parse(readFileSync(contractUrl, "utf8"));

export default defineConfig({
  define: { __PRODUCT_NAME__: JSON.stringify(info.title.replace(/ API$/, "")) },
  build: {
    rolldownOptions: {
      onwarn(warning, warn) {
        // The dashboard is a client-only bundle; server-component directives are inert.
        if (warning.code !== "MODULE_LEVEL_DIRECTIVE") warn(warning);
      },
    },
  },
});
