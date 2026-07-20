"use client";

import { useEffect, useRef } from "react";

export interface LogEntry {
  id: number;
  timestamp: string;
  kind: "node" | "run";
  nodeId?: string;
  status: string;
  summary?: string;
  isError?: boolean;
}

export interface ErrorDetail {
  nodeId: string;
  nodeName: string;
  error: string;
  loading?: boolean;
}

const STATUS_BADGE: Record<string, string> = {
  pending: "bg-gray-100 text-gray-600",
  running: "bg-amber-100 text-amber-700",
  succeeded: "bg-green-100 text-green-700",
  failed: "bg-red-100 text-red-700",
  skipped: "bg-gray-100 text-gray-500",
  cancelled: "bg-gray-100 text-gray-500",
};

function fmtTime(ts: string): string {
  const d = new Date(ts);
  return Number.isNaN(d.getTime()) ? ts : d.toLocaleTimeString();
}

interface Props {
  entries: LogEntry[];
  nodeNames: Record<string, string>;
  collapsed: boolean;
  onToggle: () => void;
  focusedNodeId: string | null;
  errorDetail: ErrorDetail | null;
  onDismissError: () => void;
}

export function RunLogPanel({
  entries,
  nodeNames,
  collapsed,
  onToggle,
  focusedNodeId,
  errorDetail,
  onDismissError,
}: Props) {
  const scrollRef = useRef<HTMLDivElement | null>(null);
  const bottomRef = useRef<HTMLDivElement | null>(null);

  // Auto-scroll to the newest entry as events stream in.
  useEffect(() => {
    if (collapsed) return;
    bottomRef.current?.scrollIntoView({ block: "nearest" });
  }, [entries.length, collapsed]);

  // Scroll the focused node's first entry into view when a node is clicked.
  useEffect(() => {
    if (collapsed || !focusedNodeId || !scrollRef.current) return;
    const el = scrollRef.current.querySelector(
      `[data-node-id="${focusedNodeId}"]`,
    );
    el?.scrollIntoView({ block: "center", behavior: "smooth" });
  }, [focusedNodeId, collapsed, entries.length]);

  const failedCount = entries.filter(
    (e) => e.kind === "node" && e.status === "failed",
  ).length;

  return (
    <div className="flex shrink-0 flex-col border-t border-gray-200 bg-white">
      <button
        onClick={onToggle}
        className="flex items-center gap-2 px-4 py-2 text-left text-sm font-semibold text-gray-900 hover:bg-gray-50"
      >
        <span className="text-gray-400">{collapsed ? "▸" : "▾"}</span>
        Run Log
        <span className="rounded-full bg-gray-100 px-2 py-0.5 text-xs font-medium text-gray-600">
          {entries.length}
        </span>
        {failedCount > 0 && (
          <span className="rounded-full bg-red-100 px-2 py-0.5 text-xs font-medium text-red-700">
            {failedCount} failed
          </span>
        )}
        <span className="ml-auto text-xs font-normal text-gray-400">
          {collapsed ? "Show" : "Hide"}
        </span>
      </button>

      {!collapsed && (
        <div className="flex h-64 flex-col">
          {errorDetail && (
            <div className="border-b border-red-200 bg-red-50 px-4 py-2 text-xs text-red-800">
              <div className="mb-1 flex items-center justify-between">
                <span className="font-semibold">
                  Error — {errorDetail.nodeName}
                </span>
                <button
                  onClick={onDismissError}
                  className="rounded px-1 text-red-500 hover:bg-red-100"
                  aria-label="Dismiss error"
                >
                  ✕
                </button>
              </div>
              {errorDetail.loading ? (
                <p className="italic text-red-500">Loading error details…</p>
              ) : (
                <pre className="max-h-32 overflow-auto whitespace-pre-wrap break-words font-mono">
                  {errorDetail.error}
                </pre>
              )}
            </div>
          )}

          <div ref={scrollRef} className="flex-1 overflow-y-auto px-2 py-1">
            {entries.length === 0 ? (
              <p className="px-2 py-4 text-center text-xs text-gray-400">
                No events yet. Run the workflow to see live updates.
              </p>
            ) : (
              entries.map((e) => {
                const name =
                  e.kind === "run"
                    ? "Run"
                    : (e.nodeId && nodeNames[e.nodeId]) || e.nodeId || "node";
                const focused =
                  e.kind === "node" && e.nodeId === focusedNodeId;
                return (
                  <div
                    key={e.id}
                    data-node-id={e.nodeId ?? ""}
                    className={`flex items-baseline gap-2 rounded px-2 py-1 font-mono text-xs ${
                      focused ? "bg-amber-50 ring-1 ring-amber-300" : ""
                    }`}
                  >
                    <span className="shrink-0 text-gray-400">
                      {fmtTime(e.timestamp)}
                    </span>
                    <span
                      className={`shrink-0 font-sans font-medium ${
                        e.kind === "run" ? "text-gray-900" : "text-gray-700"
                      }`}
                    >
                      {name}
                    </span>
                    <span
                      className={`shrink-0 rounded px-1.5 py-0.5 text-[10px] font-semibold uppercase ${
                        STATUS_BADGE[e.status] ?? "bg-gray-100 text-gray-600"
                      }`}
                    >
                      {e.status}
                    </span>
                    {e.summary && (
                      <span
                        className={`truncate ${
                          e.isError ? "text-red-600" : "text-gray-500"
                        }`}
                        title={e.summary}
                      >
                        {e.summary}
                      </span>
                    )}
                  </div>
                );
              })
            )}
            <div ref={bottomRef} />
          </div>
        </div>
      )}
    </div>
  );
}
