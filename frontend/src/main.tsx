import React from "react";
import ReactDOM from "react-dom/client";
import { BrowserRouter } from "react-router-dom";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import App from "./App";
import { AuthProvider } from "./contexts/AuthContext";
// Self-hosted variable font (no external CDN dependency — free, offline-safe).
import "@fontsource-variable/public-sans";
import "@fontsource-variable/outfit";
import "./index.css";

const queryClient = new QueryClient({
  defaultOptions: {
    queries: {
      refetchOnWindowFocus: false,
      retry: 1,
    },
  },
});

async function startWorkspace() {
  let SessionProvider = AuthProvider;
  if (import.meta.env.DEV && ["localhost", "127.0.0.1", "::1"].includes(location.hostname)) {
    const preview = new URLSearchParams(location.search).get("preview");
    if (preview === "off") sessionStorage.removeItem("leadhunter.design-preview");
    if (preview === "design") sessionStorage.setItem("leadhunter.design-preview", "1");
    if (sessionStorage.getItem("leadhunter.design-preview") === "1") {
      const { installPreviewApi, PreviewAuthProvider } = await import("./preview/local-preview");
      installPreviewApi();
      SessionProvider = PreviewAuthProvider;
      document.documentElement.dataset.preview = "design";
      if (preview === "design") document.documentElement.dataset.theme = "light";
    }
  }
  ReactDOM.createRoot(document.getElementById("root")!).render(
  <React.StrictMode>
    <QueryClientProvider client={queryClient}>
      <BrowserRouter>
        <SessionProvider>
          <App />
        </SessionProvider>
      </BrowserRouter>
    </QueryClientProvider>
  </React.StrictMode>,
);
}
void startWorkspace();
