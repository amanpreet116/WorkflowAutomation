// Maps backend run/node statuses onto the visual states the canvas renders, and
// the CSS class used to style a React Flow node wrapper for each state.

export type NodeVisualStatus =
  | "idle"
  | "pending"
  | "running"
  | "succeeded"
  | "failed"
  | "skipped";

// Backend RunStatus values: pending | running | succeeded | failed | cancelled | skipped.
export function toVisualStatus(status: string): NodeVisualStatus {
  switch (status) {
    case "pending":
      return "pending";
    case "running":
      return "running";
    case "succeeded":
      return "succeeded";
    case "failed":
    case "cancelled":
      return "failed";
    case "skipped":
      return "skipped";
    default:
      return "idle";
  }
}

// Run-level statuses that mean the run is over (no more live events coming).
export const TERMINAL_RUN_STATUSES: ReadonlySet<string> = new Set([
  "succeeded",
  "failed",
  "cancelled",
]);

// className applied to the React Flow node wrapper; styled in globals.css.
export function nodeStatusClass(status: NodeVisualStatus): string {
  return status === "idle" ? "" : `rf-status-${status}`;
}

// Per-status presentation shared by the node components (border tint + header pill).
export interface NodeStatusStyle {
  border: string;
  pill: string | null;
  pillClass: string;
}

export const NODE_STATUS_META: Record<NodeVisualStatus, NodeStatusStyle> = {
  idle: { border: "border-gray-300", pill: null, pillClass: "" },
  pending: {
    border: "border-gray-300",
    pill: "Pending",
    pillClass: "bg-gray-100 text-gray-600",
  },
  running: {
    border: "border-amber-400",
    pill: "Running",
    pillClass: "bg-amber-100 text-amber-700",
  },
  succeeded: {
    border: "border-green-500",
    pill: "Succeeded",
    pillClass: "bg-green-100 text-green-700",
  },
  failed: {
    border: "border-red-500",
    pill: "Failed",
    pillClass: "bg-red-100 text-red-700",
  },
  skipped: {
    border: "border-gray-300",
    pill: "Skipped",
    pillClass: "bg-gray-100 text-gray-500",
  },
};
