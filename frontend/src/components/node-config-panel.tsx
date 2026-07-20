"use client";

import { type Node } from "@xyflow/react";
import { useEffect, useState } from "react";

// A node's `kind` selects which config form to show. Only "http_request" and
// "ai_processing" have bespoke forms; the rest use a generic JSON editor.
export type NodeKind =
  | "file_upload"
  | "http_request"
  | "ai_processing"
  | "ocr"
  | "database_operation"
  | "email_notification"
  | "conditional_logic"
  | "scheduled_task";

export interface NodeData {
  label: string;
  kind: NodeKind;
  config?: Record<string, unknown>;
  status?: string;
  [key: string]: unknown;
}

const HTTP_METHODS = ["GET", "POST", "PUT", "PATCH", "DELETE"];
const AI_PROVIDERS = ["OpenAI", "Anthropic", "Google", "Local"];

const inputClass =
  "w-full rounded-md border border-gray-300 px-2 py-1.5 text-sm outline-none focus:border-gray-900 focus:ring-1 focus:ring-gray-900";
const labelClass = "mb-1 block text-xs font-medium text-gray-700";

interface Props {
  node: Node<NodeData> | null;
  onSave: (nodeId: string, config: Record<string, unknown>) => void;
  onClose: () => void;
}

export function NodeConfigPanel({ node, onSave, onClose }: Props) {
  // Local draft — initialized from the node's config each time a different node
  // is opened. Discarded (never propagated) unless the user hits Save.
  const [draft, setDraft] = useState<Record<string, unknown>>({});
  const [jsonText, setJsonText] = useState("{}");
  const [jsonError, setJsonError] = useState<string | null>(null);

  useEffect(() => {
    const config = node?.data.config ?? {};
    setDraft(config);
    setJsonText(JSON.stringify(config, null, 2));
    setJsonError(null);
  }, [node?.id]); // re-init only when a different node is selected

  if (!node) return null;

  const kind = node.data.kind;
  const set = (key: string, value: unknown) =>
    setDraft((d) => ({ ...d, [key]: value }));

  function handleSave() {
    if (!node) return;
    if (kind !== "http_request" && kind !== "ai_processing") {
      // Generic JSON editor: validate before saving.
      try {
        const parsed = JSON.parse(jsonText || "{}");
        onSave(node.id, parsed as Record<string, unknown>);
        onClose();
      } catch {
        setJsonError("Invalid JSON — please fix before saving.");
      }
      return;
    }
    onSave(node.id, draft);
    onClose();
  }

  return (
    <div className="absolute right-0 top-0 z-10 flex h-full w-80 flex-col border-l border-gray-200 bg-white shadow-xl">
      <div className="flex items-center justify-between border-b border-gray-200 px-4 py-3">
        <div>
          <h2 className="text-sm font-semibold text-gray-900">{node.data.label}</h2>
          <p className="text-xs text-gray-500">Configure node</p>
        </div>
        <button
          onClick={onClose}
          aria-label="Close panel"
          className="rounded p-1 text-gray-400 transition hover:bg-gray-100 hover:text-gray-700"
        >
          ✕
        </button>
      </div>

      <div className="flex-1 overflow-y-auto p-4">
        {kind === "http_request" && (
          <div className="space-y-3">
            <div>
              <label className={labelClass}>Method</label>
              <select
                className={inputClass}
                value={(draft.method as string) ?? "GET"}
                onChange={(e) => set("method", e.target.value)}
              >
                {HTTP_METHODS.map((m) => (
                  <option key={m} value={m}>
                    {m}
                  </option>
                ))}
              </select>
            </div>
            <div>
              <label className={labelClass}>URL</label>
              <input
                className={inputClass}
                placeholder="https://api.example.com/endpoint"
                value={(draft.url as string) ?? ""}
                onChange={(e) => set("url", e.target.value)}
              />
            </div>
            <div>
              <label className={labelClass}>Headers (one per line, e.g. Key: Value)</label>
              <textarea
                className={`${inputClass} h-24 font-mono`}
                placeholder={"Authorization: Bearer ...\nContent-Type: application/json"}
                value={(draft.headers as string) ?? ""}
                onChange={(e) => set("headers", e.target.value)}
              />
            </div>
            <div>
              <label className={labelClass}>Body</label>
              <textarea
                className={`${inputClass} h-28 font-mono`}
                placeholder='{ "key": "value" }'
                value={(draft.body as string) ?? ""}
                onChange={(e) => set("body", e.target.value)}
              />
            </div>
          </div>
        )}

        {kind === "ai_processing" && (
          <div className="space-y-3">
            <div>
              <label className={labelClass}>Provider</label>
              <select
                className={inputClass}
                value={(draft.provider as string) ?? "OpenAI"}
                onChange={(e) => set("provider", e.target.value)}
              >
                {AI_PROVIDERS.map((p) => (
                  <option key={p} value={p}>
                    {p}
                  </option>
                ))}
              </select>
            </div>
            <div>
              <label className={labelClass}>Prompt Template</label>
              <textarea
                className={`${inputClass} h-48`}
                placeholder="Summarize the following text: {{input}}"
                value={(draft.promptTemplate as string) ?? ""}
                onChange={(e) => set("promptTemplate", e.target.value)}
              />
            </div>
          </div>
        )}

        {kind !== "http_request" && kind !== "ai_processing" && (
          <div className="space-y-2">
            <label className={labelClass}>Config (JSON)</label>
            <p className="text-xs text-gray-500">
              Placeholder editor — a dedicated form for this node type comes later.
            </p>
            <textarea
              className={`${inputClass} h-64 font-mono`}
              value={jsonText}
              onChange={(e) => {
                setJsonText(e.target.value);
                setJsonError(null);
              }}
            />
            {jsonError && <p className="text-xs text-red-600">{jsonError}</p>}
          </div>
        )}
      </div>

      <div className="flex gap-2 border-t border-gray-200 p-4">
        <button
          onClick={handleSave}
          className="flex-1 rounded-md bg-gray-900 px-4 py-2 text-sm font-medium text-white transition hover:bg-gray-800"
        >
          Save
        </button>
        <button
          onClick={onClose}
          className="rounded-md border border-gray-300 px-4 py-2 text-sm font-medium text-gray-700 transition hover:bg-gray-100"
        >
          Cancel
        </button>
      </div>
    </div>
  );
}
