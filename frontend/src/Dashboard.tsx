import DetailPanel from "./components/DetailPanel";
import Shortcuts from "./components/Shortcuts";
import SummaryBar from "./components/SummaryBar";
import TestList from "./components/TestList";
import TopBar from "./components/TopBar";
import Workspace from "./components/Workspace";

export default function Dashboard() {
  return (
    <div className="flex h-dvh min-w-[1080px] flex-col">
      <TopBar />
      <main className="grid min-h-0 flex-1 grid-cols-[290px_minmax(0,1fr)_330px] 2xl:grid-cols-[340px_minmax(0,1fr)_400px]">
        <TestList />
        <Workspace />
        <DetailPanel />
      </main>
      <SummaryBar />
      <Shortcuts />
    </div>
  );
}
