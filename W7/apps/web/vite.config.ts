import { defineConfig } from "vite";

const backend = process.env.CAREER_API_ORIGIN || "http://127.0.0.1:8000";

export default defineConfig({
  server: { proxy: { "/api": backend, "/healthz": backend } },
});
