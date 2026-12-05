import { defineConfig } from "vite";
import react from "@vitejs/plugin-react";
// The Flask API (app.py) runs on 127.0.0.1:5000. In dev we proxy /api to it,
// so the NDJSON resolution stream flows through Vite with hot reload on the UI.
// The production build (npm run build) emits ../frontend/dist, which Flask
// serves directly, so one `python app.py` then serves the whole app.
export default defineConfig({
    plugins: [react()],
    build: { outDir: "dist" },
    server: {
        port: 5173,
        strictPort: true,
        proxy: {
            "/api": {
                target: "http://127.0.0.1:5000",
                changeOrigin: true,
            },
        },
    },
});
