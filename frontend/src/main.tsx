import { StrictMode } from "react";
import { createRoot } from "react-dom/client";
import App from "./App";
import "./styles.css";

const root = document.getElementById("root");
if (!root) {
  throw new Error("Элемент для монтирования интерфейса не найден");
}

createRoot(root).render(
  <StrictMode>
    <App />
  </StrictMode>,
);
