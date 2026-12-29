import { defineConfig } from "oxfmt";

export default defineConfig({
  ignorePatterns: ["node_modules/", ".venv/", "jobs/", "__pycache__/", ".git/"],
  printWidth: 100,
  tabWidth: 2,
  useTabs: false,
  semi: true,
  singleQuote: false,
  trailingComma: "all",
  endOfLine: "lf",
  insertFinalNewline: true,
});
