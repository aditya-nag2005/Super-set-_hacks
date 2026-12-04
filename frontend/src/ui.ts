import { create } from "zustand";

export type View = "path" | "map" | "diff" | "events";
export const VIEWS: [View, string][] = [["path", "Data path"], ["map", "Failure map"], ["diff", "Diff"], ["events", "Events"]];

type Ui = { view: View; pinned: boolean; help: boolean; open: (v: View) => void; auto: (v: View) => void; unpin: () => void; setHelp: (h: boolean) => void };

export const useUi = create<Ui>((set) => ({
  view: "path", pinned: false, help: false,
  open: (view) => set({ view, pinned: true }),
  // Follow the pipeline only until the user picks a view.
  auto: (view) => set((s) => (s.pinned ? s : { view })),
  unpin: () => set({ view: "path", pinned: false }),
  setHelp: (help) => set({ help }),
}));
