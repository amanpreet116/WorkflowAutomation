"use client";

import { Handle, Position, type Node, type NodeProps } from "@xyflow/react";

import { HANDLE_CLASS } from "@/components/nodes/http-request-node";
import { NODE_STATUS_META, type NodeVisualStatus } from "@/lib/run-status";

export interface GenericNodeData {
  label: string;
  kind?: string;
  config?: Record<string, unknown>;
  status?: NodeVisualStatus;
  [key: string]: unknown;
}

export type GenericNodeType = Node<GenericNodeData, "generic">;

function summary(config?: Record<string, unknown>): string {
  if (!config || Object.keys(config).length === 0) return "Not configured";
  return `${Object.keys(config).length} field(s) configured`;
}

// Generic node used for every type that doesn't have a bespoke component yet.
// Matches the HTTP node's left(target)→right(source) handle layout so wiring is
// consistent and easy across the whole canvas.
export function GenericNode({ data, selected }: NodeProps<GenericNodeType>) {
  const status: NodeVisualStatus = data.status ?? "idle";
  const meta = NODE_STATUS_META[status] ?? NODE_STATUS_META.idle;

  return (
    <div
      data-status={status}
      className={`min-w-[190px] rounded-lg border bg-white shadow-sm transition ${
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
          className="flex h-6 w-6 items-center justify-center rounded bg-gray-700 text-xs font-bold text-white"
        >
          {(data.label ?? "?").charAt(0).toUpperCase()}
        </span>
        <span className="text-sm font-semibold text-gray-900">
          {data.label ?? "Node"}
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
        <p className="truncate text-xs text-gray-500">{summary(data.config)}</p>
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
