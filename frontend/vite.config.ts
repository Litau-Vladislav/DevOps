import react from "@vitejs/plugin-react";
import { defineConfig } from "vite";

export default defineConfig(({ command }) => ({
  plugins: [react()],
  base: command === "build" ? "/DevOps/" : "/",
  envDir: false,
  server: {
    host: "localhost",
    port: 5173,
    strictPort: true,
  },
}));
