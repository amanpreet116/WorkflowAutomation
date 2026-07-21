"use client";

import { type Node } from "@xyflow/react";
import { useEffect, useRef, useState } from "react";

import { ApiError, api, uploadFileToUrl } from "@/lib/api";

// A node's `kind` selects which config form to show. "http_request",
// "ai_processing" and "file_upload" have bespoke forms; the rest use a generic
// JSON editor.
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

// Cron presets for the Scheduled Task node. Cron is interpreted in UTC by the
// backend scheduler. "Custom" lets advanced users type a raw expression.
const CRON_PRESETS: { label: string; value: string }[] = [
  { label: "Every minute", value: "* * * * *" },
  { label: "Every 5 minutes", value: "*/5 * * * *" },
  { label: "Every 15 minutes", value: "*/15 * * * *" },
  { label: "Every hour", value: "0 * * * *" },
  { label: "Daily at 9:00 (UTC)", value: "0 9 * * *" },
  { label: "Weekdays at 9:00 (UTC)", value: "0 9 * * 1-5" },
];

const inputClass =
  "w-full rounded-md border border-gray-300 px-2 py-1.5 text-sm outline-none focus:border-gray-900 focus:ring-1 focus:ring-gray-900";
const labelClass = "mb-1 block text-xs font-medium text-gray-700";

function formatSize(bytes: number | undefined): string {
  if (bytes == null) return "";
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
}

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
  const [uploadProgress, setUploadProgress] = useState<number | null>(null);
  const [uploadError, setUploadError] = useState<string | null>(null);
  const fileInputRef = useRef<HTMLInputElement | null>(null);

  useEffect(() => {
    const config = node?.data.config ?? {};
    setDraft(config);
    setJsonText(JSON.stringify(config, null, 2));
    setJsonError(null);
    setUploadProgress(null);
    setUploadError(null);
  }, [node?.id]); // re-init only when a different node is selected

  if (!node) return null;

  const kind = node.data.kind;
  const usesDraftForm =
    kind === "http_request" ||
    kind === "ai_processing" ||
    kind === "file_upload" ||
    kind === "scheduled_task";
  const set = (key: string, value: unknown) =>
    setDraft((d) => ({ ...d, [key]: value }));

  async function handleFileChange(event: React.ChangeEvent<HTMLInputElement>) {
    const file = event.target.files?.[0];
    if (!file) return;
    setUploadError(null);
    setUploadProgress(0);
    const contentType = file.type || "application/octet-stream";
    try {
      const { file_key, upload_url } = await api.createUploadUrl(
        file.name,
        contentType,
      );
      await uploadFileToUrl(upload_url, file, setUploadProgress);
      // Store only the reference (key + metadata), never the file itself.
      setDraft((d) => ({
        ...d,
        file_key,
        filename: file.name,
        size: file.size,
        content_type: contentType,
      }));
      setUploadProgress(100);
    } catch (err) {
      setUploadProgress(null);
      setUploadError(
        err instanceof ApiError
          ? err.message
          : err instanceof Error
            ? err.message
            : "Upload failed.",
      );
    } finally {
      if (fileInputRef.current) fileInputRef.current.value = "";
    }
  }

  function handleSave() {
    if (!node) return;
    if (!usesDraftForm) {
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

        {kind === "file_upload" && (
          <div className="space-y-3">
            <div>
              <label className={labelClass}>File</label>
              <p className="mb-2 text-xs text-gray-500">
                The file uploads directly to storage. Only its reference (key) is
                saved on the node.
              </p>
              <input
                ref={fileInputRef}
                type="file"
                onChange={handleFileChange}
                disabled={uploadProgress !== null && uploadProgress < 100}
                className="block w-full text-xs text-gray-700 file:mr-3 file:rounded-md file:border-0 file:bg-gray-900 file:px-3 file:py-2 file:text-xs file:font-medium file:text-white hover:file:bg-gray-800 disabled:opacity-60"
              />
            </div>

            {uploadProgress !== null && (
              <div>
                <div className="mb-1 flex justify-between text-xs text-gray-600">
                  <span>
                    {uploadProgress < 100 ? "Uploading…" : "Upload complete"}
                  </span>
                  <span>{uploadProgress}%</span>
                </div>
                <div className="h-2 w-full overflow-hidden rounded bg-gray-200">
                  <div
                    className={`h-full transition-all ${
                      uploadProgress < 100 ? "bg-amber-500" : "bg-green-500"
                    }`}
                    style={{ width: `${uploadProgress}%` }}
                  />
                </div>
              </div>
            )}

            {uploadError && (
              <p className="rounded bg-red-50 px-2 py-1 text-xs text-red-700">
                {uploadError}
              </p>
            )}

            {draft.file_key ? (
              <div className="space-y-1 rounded-md border border-gray-200 bg-gray-50 p-3 text-xs">
                <div className="font-medium text-gray-900">
                  {(draft.filename as string) ?? "Uploaded file"}
                </div>
                <div className="text-gray-500">
                  {formatSize(draft.size as number | undefined)}
                  {draft.content_type ? ` · ${draft.content_type}` : ""}
                </div>
                <div className="break-all font-mono text-[10px] text-gray-400">
                  {draft.file_key as string}
                </div>
              </div>
            ) : (
              <p className="text-xs text-gray-400">No file uploaded yet.</p>
            )}
          </div>
        )}

        {kind === "scheduled_task" && (
          <div className="space-y-3">
            <label className="flex items-center gap-2 text-sm text-gray-800">
              <input
                type="checkbox"
                checked={(draft.active as boolean) ?? true}
                onChange={(e) => set("active", e.target.checked)}
                className="h-4 w-4 rounded border-gray-300"
              />
              Schedule active
            </label>

            <div>
              <label className={labelClass}>Preset</label>
              <select
                className={inputClass}
                value={
                  CRON_PRESETS.some((p) => p.value === (draft.cron as string))
                    ? (draft.cron as string)
                    : "custom"
                }
                onChange={(e) => {
                  if (e.target.value !== "custom") set("cron", e.target.value);
                }}
              >
                {CRON_PRESETS.map((p) => (
                  <option key={p.value} value={p.value}>
                    {p.label}
                  </option>
                ))}
                <option value="custom">Custom…</option>
              </select>
            </div>

            <div>
              <label className={labelClass}>Cron expression</label>
              <input
                className={`${inputClass} font-mono`}
                placeholder="* * * * *"
                value={(draft.cron as string) ?? ""}
                onChange={(e) => set("cron", e.target.value)}
              />
              <p className="mt-1 text-xs text-gray-500">
                Standard 5-field cron (min hour day month weekday), UTC. Runs are
                checked once a minute.
              </p>
            </div>
          </div>
        )}

        {!usesDraftForm && (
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
