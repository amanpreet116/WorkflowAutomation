"use client";

import { Handle, Position, type Node, type NodeProps } from "@xyflow/react";

import { NODE_STATUS_META, type NodeVisualStatus } from "@/lib/run-status";

export type NodeRunStatus = NodeVisualStatus;

export interface HttpRequestConfig {
  method?: string;
  url?: string;
}

export interface HttpRequestNodeData {
  label: string;
  config?: HttpRequestConfig;
  status?: NodeRunStatus;
  [key: string]: unknown;
}

export type HttpRequestNodeType = Node<HttpRequestNodeData, "http_request">;

// Shared handle styling: large, high-contrast hit targets that are easy to grab.
export const HANDLE_CLASS =
  "!h-4 !w-4 !border-2 !border-white !bg-gray-600 hover:!bg-gray-900 hover:!scale-125 transition";

function configSummary(config?: HttpRequestConfig): string {
  if (!config || !config.url) return "Not configured";
  const method = (config.method ?? "GET").toUpperCase();
  return `${method} ${config.url}`;
}

export function HttpRequestNode({ data, selected }: NodeProps<HttpRequestNodeType>) {
  const status: NodeRunStatus = data.status ?? "idle";
  const meta = NODE_STATUS_META[status] ?? NODE_STATUS_META.idle;

  return (
    <div
      // `data-status` drives the pending/running/succeeded/failed/skipped styling.
      data-status={status}
      className={`min-w-[200px] rounded-lg border bg-white shadow-sm transition ${
        selected ? "border-gray-900" : meta.border
      }`}
    >
      <Handle
        type="target"
        position={Position.Left}
        title="Incoming connection"
        className={HANDLE_CLASS}
      />

      <div className="flex items-center gap-2 rounded-t-lg border-b border-gray-200 bg-gray-50 px-3 py-2">
        <span
          aria-hidden
          className="flex h-6 w-6 items-center justify-center rounded bg-gray-900 text-xs font-bold text-white"
        >
          {"</>"}
        </span>
        <span className="text-sm font-semibold text-gray-900">
          {data.label ?? "HTTP Request"}
        </span>
        {meta.pill && (
          <span
            className={`ml-auto rounded px-1.5 py-0.5 text-[10px] font-semibold uppercase tracking-wide ${meta.pillClass}`}
          >
            {meta.pill}
          </span>
        )}
      </div>

      <div className="px-3 py-2">
        <p className="truncate text-xs text-gray-600" title={configSummary(data.config)}>
          {configSummary(data.config)}
        </p>
      </div>

      <Handle
        type="source"
        position={Position.Right}
        title="Drag to connect to another node"
        className={HANDLE_CLASS}
      />
    </div>
  );
}
