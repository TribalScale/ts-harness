import React from "react";
import { createRoot } from "react-dom/client";
import "@astryxdesign/core/reset.css";
import "@astryxdesign/core/astryx.css";
import App from "./App";
import { AppTheme } from "./theme/AppTheme";
import "./styles.css";

const root = document.getElementById("root");
if (root) {
  createRoot(root).render(
    <React.StrictMode>
      <AppTheme>
        <App />
      </AppTheme>
    </React.StrictMode>
  );
}
