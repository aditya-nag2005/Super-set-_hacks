import { useEffect, useSyncExternalStore } from "react";
import Dashboard from "./Dashboard";
import Landing from "./landing/Landing";

const subscribe = (cb: () => void) => { addEventListener("hashchange", cb); return () => removeEventListener("hashchange", cb); };

export default function App() {
  const inApp = useSyncExternalStore(subscribe, () => location.hash.startsWith("#/app"));
  useEffect(() => { scrollTo({ top: 0, behavior: "instant" }); }, [inApp]);
  return inApp ? <Dashboard /> : <Landing />;
}
