import js from "@eslint/js";
import { defineConfig, globalIgnores } from "eslint/config";
import tseslint from "typescript-eslint";

export default defineConfig(globalIgnores(["src/generated/**"]), {
  files: ["src/**/*.{ts,tsx}"],
  extends: [js.configs.recommended, tseslint.configs.recommended],
});
