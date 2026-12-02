import { StrictMode } from "react";
import { createRoot } from "react-dom/client";

// Tự host font với đúng 2 subset latin + vietnamese (không gọi Google Fonts/CDN).
import "@fontsource/lexend/latin-500.css";
import "@fontsource/lexend/vietnamese-500.css";
import "@fontsource/lexend/latin-600.css";
import "@fontsource/lexend/vietnamese-600.css";
import "@fontsource/lexend/latin-700.css";
import "@fontsource/lexend/vietnamese-700.css";

import "@fontsource/source-sans-3/latin-400.css";
import "@fontsource/source-sans-3/vietnamese-400.css";
import "@fontsource/source-sans-3/latin-500.css";
import "@fontsource/source-sans-3/vietnamese-500.css";
import "@fontsource/source-sans-3/latin-600.css";
import "@fontsource/source-sans-3/vietnamese-600.css";
import "@fontsource/source-sans-3/latin-700.css";
import "@fontsource/source-sans-3/vietnamese-700.css";

import { App } from "./App";
import "./index.css";

const rootElement = document.getElementById("root");
if (!rootElement) {
  throw new Error("Không tìm thấy phần tử gốc #root.");
}

createRoot(rootElement).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
