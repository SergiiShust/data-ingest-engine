import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";

// The browser calls /api/... on this dev server.
// Vite forwards ("proxies") those calls to the Python engine.
export default defineConfig({
  plugins: [react()],
  server: {
    port: 5173,
    proxy: {
      "/api": process.env.ENGINE_URL || "http://localhost:8000",
    },
  },
});
