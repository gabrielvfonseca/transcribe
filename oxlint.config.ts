import { defineConfig } from "oxlint";

export default defineConfig({
  ignorePatterns: ["node_modules/", ".venv/", "jobs/", "__pycache__/", ".git/"],
  env: {
    browser: true,
    builtin: true,
  },
  categories: {
    correctness: "error",
    suspicious: "warn",
  },
  rules: {
    "no-unused-vars": "warn",
    "no-console": "off",
  },
});
