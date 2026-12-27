import tailwindcss from "@tailwindcss/vite";
import react from "@vitejs/plugin-react";
import { defineConfig, loadEnv } from "vite";

// The backend has no API gateway: each service owns a path prefix on its own port. In development the Vite dev
// server proxies those prefixes, so the browser only ever talks to one origin (no CORS problems, same URLs as a
// future reverse proxy would use). Override targets in frontend/.env.local if your ports differ.
export default defineConfig(({ mode }) => {
  const env = loadEnv(mode, process.cwd(), "");
  const user = env.KLS_USER_SERVICE ?? "http://localhost:8001";
  const docs = env.KLS_DOCUMENT_SERVICE ?? "http://localhost:8002";
  const chat = env.KLS_CHAT_SERVICE ?? "http://localhost:8008";
  const to = (target: string) => ({ target, changeOrigin: true });

  return {
    plugins: [react(), tailwindcss()],
    server: {
      port: 5173,
      proxy: {
        "/api/v1/auth": to(user),
        "/api/v1/users": to(user),
        "/api/v1/documents": to(docs),
        "/api/v1/chat": to(chat),
        "/api/v1/conversations": to(chat),
        "/api/v1/system": to(chat),
      },
    },
    test: { environment: "node", include: ["src/**/*.test.{ts,tsx}"] },
  };
});
