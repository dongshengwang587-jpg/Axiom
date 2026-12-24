import { fileURLToPath } from "node:url";
import { defineConfig } from "vite";

const target = "http://127.0.0.1:8000";
const proxy = {
  "/auth": { target, changeOrigin: true },
  "/conversations": { target, changeOrigin: true },
};

export default defineConfig({
  build: {
    rollupOptions: {
      input: {
        login: fileURLToPath(new URL("./index.html", import.meta.url)),
        workspace: fileURLToPath(new URL("./workspace.html", import.meta.url)),
        legacyLogin: fileURLToPath(new URL("./login.html", import.meta.url)),
      },
    },
  },
  server: {
    host: "127.0.0.1",
    port: 5173,
    strictPort: true,
    proxy,
  },
  preview: { proxy },
});
