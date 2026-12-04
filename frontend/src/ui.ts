import { create } from "zustand";

export type View = "path" | "map" | "diff" | "versions" | "events";
export const VIEWS: [View, string][] = [["path", "Data path"], ["map", "Failure map"], ["diff", "Diff"], ["versions", "Versions"], ["events", "Events"]];

/** Right panel: the selected eval itself, or the leak it found. */
export type Detail = "eval" | "finding";

type Ui = {
  view: View; pinned: boolean; help: boolean; detail: Detail;
  open: (v: View) => void; auto: (v: View) => void; unpin: () => void; setHelp: (h: boolean) => void; setDetail: (d: Detail) => void;
};

export const useUi = create<Ui>((set) => ({
  view: "path", pinned: false, help: false, detail: "finding",
  setDetail: (detail) => set({ detail }),
  open: (view) => set({ view, pinned: true }),
  // Follow the pipeline only until the user picks a view.
  auto: (view) => set((s) => (s.pinned ? s : { view })),
  unpin: () => set({ view: "path", pinned: false }),
  setHelp: (help) => set({ help }),
}));
