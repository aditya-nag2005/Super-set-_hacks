import { createRoot } from "react-dom/client";
import "@fontsource-variable/geist";
import "@fontsource-variable/geist-mono";
import "@xyflow/react/dist/style.css";
import "react-diff-view/style/index.css";
import "./index.css";
import App from "./App";

createRoot(document.getElementById("root")!).render(<App />);
