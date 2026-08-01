"use client";

import {
  addEdge,
  Background,
  BackgroundVariant,
  Controls,
  MiniMap,
  ReactFlow,
  ReactFlowProvider,
  useEdgesState,
  useNodesState,
  useReactFlow,
  type Connection,
  type Edge,
  type Node,
} from "@xyflow/react";
import Link from "next/link";
import { useRouter, useSearchParams } from "next/navigation";
import { Suspense, useCallback, useEffect, useRef, useState } from "react";

import "@xyflow/react/dist/style.css";

import { GenericNode } from "@/components/nodes/generic-node";
import { HttpRequestNode } from "@/components/nodes/http-request-node";
import {
  NodeConfigPanel,
  type NodeData,
  type NodeKind,
} from "@/components/node-config-panel";
import {
  RunLogPanel,
  type ErrorDetail,
  type LogEntry,
} from "@/components/run-log-panel";
import { Toast, type ToastState } from "@/components/toast";
import { ApiError, api, runEventsWsUrl, type NodeExecution } from "@/lib/api";
import {
  TERMINAL_RUN_STATUSES,
  nodeStatusClass,
  toVisualStatus,
  type NodeVisualStatus,
} from "@/lib/run-status";

// Compact one-line summary for a live event's output/error, for the log panel.
function summarizeEvent(evt: {
  output_summary?: unknown;
  error?: string;
  retry_count?: number;
}): string | undefined {
  const parts: string[] = [];
  const os = evt.output_summary;
  if (os && typeof os === "object") {
    if ("status_code" in os) parts.push(`HTTP ${(os as { status_code: unknown }).status_code}`);
    else if ("placeholder" in os) parts.push("placeholder");
    else parts.push(JSON.stringify(os));
  } else if (typeof os === "string" && os) {
    parts.push(os);
  }
  if (typeof evt.retry_count === "number" && evt.retry_count > 0) {
    parts.push(`retry #${evt.retry_count}`);
  }
  if (evt.error) parts.push(evt.error);
  return parts.length ? parts.join(" · ") : undefined;
}

// Compact summary for a persisted NodeExecution (used when seeding the log on
// return to an existing run).
function summarizeExecution(ne: NodeExecution): string | undefined {
  const parts: string[] = [];
  const code = ne.output_data?.status_code;
  if (code !== undefined) parts.push(`HTTP ${code}`);
  if (ne.retry_count > 0) parts.push(`retry #${ne.retry_count}`);
  if (ne.error) parts.push(ne.error);
  return parts.length ? parts.join(" · ") : undefined;
}

// Live-stream connection state for the currently-watched run.
type WsStatus = "idle" | "connecting" | "connected" | "disconnected";

const USE_POLLING =
  process.env.NEXT_PUBLIC_REALTIME_MODE?.toLowerCase() === "polling";

const WS_INDICATOR: Record<
  Exclude<WsStatus, "idle">,
  { label: string; dot: string; text: string }
> = {
  connecting: { label: "Connecting…", dot: "bg-amber-400", text: "text-amber-600" },
  connected: { label: "Live", dot: "bg-green-500", text: "text-green-600" },
  disconnected: { label: "Disconnected", dot: "bg-gray-400", text: "text-gray-500" },
};

// Custom node components registered with React Flow. "http_request" has a
// bespoke component; every other type uses the shared GenericNode. Both use the
// same left(target)→right(source) handle layout so wiring is consistent.
const nodeTypes = {
  http_request: HttpRequestNode,
  generic: GenericNode,
};

// Every registered type styles itself from `data.status` (via its data-status
// hook), so none of them need the wrapper-ring className.
const CUSTOM_NODE_TYPES = new Set(Object.keys(nodeTypes));

// Palette items: `label` is shown to the user; `rfType` is the React Flow node
// type; `kind` selects which config form opens.
const PALETTE_ITEMS: { label: string; rfType: string; kind: NodeKind }[] = [
  { label: "File Upload", rfType: "generic", kind: "file_upload" },
  { label: "HTTP Request", rfType: "http_request", kind: "http_request" },
  { label: "AI Processing", rfType: "generic", kind: "ai_processing" },
  { label: "OCR", rfType: "generic", kind: "ocr" },
  { label: "Database Operation", rfType: "generic", kind: "database_operation" },
  { label: "Email Notification", rfType: "generic", kind: "email_notification" },
  { label: "Conditional Logic", rfType: "generic", kind: "conditional_logic" },
  { label: "Scheduled Task", rfType: "generic", kind: "scheduled_task" },
];

// Old workflows saved before the generic component existed used type "default"
// (top/bottom handles). Normalize them to "generic" so their handles line up.
function normalizeNodeType(node: Node<NodeData>): Node<NodeData> {
  if (node.type === "http_request") return node;
  if (node.type === "generic") return node;
  return { ...node, type: "generic" };
}

const DRAG_MIME = "application/reactflow";

let nodeCounter = 0;
function nextNodeId(): string {
  nodeCounter += 1;
  return `node_${Date.now()}_${nodeCounter}`;
}

type LoadError =
  | { kind: "notfound" }
  | { kind: "unauthorized" }
  | { kind: "generic"; message: string };

function Palette() {
  function handleDragStart(
    event: React.DragEvent,
    item: (typeof PALETTE_ITEMS)[number],
  ) {
    event.dataTransfer.setData(DRAG_MIME, JSON.stringify(item));
    event.dataTransfer.effectAllowed = "move";
  }

  return (
    <aside className="w-60 shrink-0 border-r border-gray-200 bg-white p-4">
      <h2 className="mb-1 text-sm font-semibold text-gray-900">Node Palette</h2>
      <p className="mb-4 text-xs text-gray-500">Drag a node onto the canvas.</p>
      <div className="space-y-2">
        {PALETTE_ITEMS.map((item) => (
          <div
            key={item.label}
            draggable
            onDragStart={(e) => handleDragStart(e, item)}
            className="cursor-grab rounded-md border border-gray-300 bg-gray-50 px-3 py-2 text-sm text-gray-800 transition hover:border-gray-900 hover:bg-white active:cursor-grabbing"
          >
            {item.label}
          </div>
        ))}
      </div>
    </aside>
  );
}

function BuilderInner({ workflowId }: { workflowId?: string }) {
  const router = useRouter();
  const searchParams = useSearchParams();
  const runParam = searchParams.get("run");
  const { screenToFlowPosition } = useReactFlow();

  const [name, setName] = useState("");
  const [description, setDescription] = useState("");
  const [nodes, setNodes, onNodesChange] = useNodesState<Node<NodeData>>([]);
  const [edges, setEdges, onEdgesChange] = useEdgesState<Edge>([]);
  const [selectedNodeId, setSelectedNodeId] = useState<string | null>(null);

  const [loading, setLoading] = useState<boolean>(Boolean(workflowId));
  const [loadError, setLoadError] = useState<LoadError | null>(null);
  const [saving, setSaving] = useState(false);
  const [running, setRunning] = useState(false);
  const [wsStatus, setWsStatus] = useState<WsStatus>("idle");
  const wsRef = useRef<WebSocket | null>(null);
  // Latest visual status per node id — kept in a ref so event handlers can read
  // it synchronously (e.g. to count failed nodes) without stale closures.
  const nodeStatusRef = useRef<Record<string, NodeVisualStatus>>({});
  // Guards the auto-reconnect effect so it only fires once per run id.
  const reconnectHandledRef = useRef<string | null>(null);
  const [toast, setToast] = useState<ToastState | null>(null);
  const toastTimer = useRef<ReturnType<typeof setTimeout> | null>(null);

  // Run event log (bottom drawer).
  const [logEntries, setLogEntries] = useState<LogEntry[]>([]);
  const [logCollapsed, setLogCollapsed] = useState(true);
  const [focusedLogNodeId, setFocusedLogNodeId] = useState<string | null>(null);
  const [errorDetail, setErrorDetail] = useState<ErrorDetail | null>(null);
  const logIdRef = useRef(0);
  const activeRunIdRef = useRef<string | null>(null);

  const appendLog = useCallback((entry: Omit<LogEntry, "id">) => {
    logIdRef.current += 1;
    const withId = { ...entry, id: logIdRef.current };
    setLogEntries((prev) => [...prev, withId]);
  }, []);

  const showToast = useCallback((type: ToastState["type"], message: string) => {
    setToast({ type, message });
    if (toastTimer.current) clearTimeout(toastTimer.current);
    toastTimer.current = setTimeout(() => setToast(null), 3500);
  }, []);

  useEffect(() => {
    return () => {
      if (toastTimer.current) clearTimeout(toastTimer.current);
    };
  }, []);

  // Apply a visual status to a node: default nodes get a wrapper ring className,
  // the custom node reads `data.status` via its data-status hook.
  const writeStatus = useCallback(
    (node: Node<NodeData>, visual: NodeVisualStatus): Node<NodeData> => {
      const isCustom = node.type ? CUSTOM_NODE_TYPES.has(node.type) : false;
      return {
        ...node,
        data: { ...node.data, status: visual },
        className: isCustom ? undefined : nodeStatusClass(visual),
      };
    },
    [],
  );

  const setNodeStatus = useCallback(
    (nodeId: string, status: string) => {
      const visual = toVisualStatus(status);
      nodeStatusRef.current[nodeId] = visual;
      setNodes((nds) =>
        nds.map((n) => (n.id === nodeId ? writeStatus(n, visual) : n)),
      );
    },
    [setNodes, writeStatus],
  );

  // Bulk-apply statuses (from a fetched run) or reset (empty map -> all pending).
  const applyNodeStatuses = useCallback(
    (statusById: Record<string, string>, fallback: NodeVisualStatus) => {
      const next: Record<string, NodeVisualStatus> = {};
      setNodes((nds) =>
        nds.map((n) => {
          const raw = statusById[n.id];
          const visual = raw ? toVisualStatus(raw) : fallback;
          next[n.id] = visual;
          return writeStatus(n, visual);
        }),
      );
      nodeStatusRef.current = next;
    },
    [setNodes, writeStatus],
  );

  // Load an existing workflow on mount and populate the canvas.
  useEffect(() => {
    if (!workflowId) return;
    let active = true;
    (async () => {
      setLoading(true);
      setLoadError(null);
      try {
        const wf = await api.getWorkflow(workflowId);
        if (!active) return;
        setName(wf.name);
        setDescription(wf.description ?? "");
        const graph = wf.graph_json ?? {};
        const loadedNodes = (
          Array.isArray(graph.nodes) ? graph.nodes : []
        ) as Node<NodeData>[];
        setNodes(loadedNodes.map(normalizeNodeType));
        setEdges((Array.isArray(graph.edges) ? graph.edges : []) as Edge[]);
      } catch (err) {
        if (!active) return;
        if (err instanceof ApiError) {
          if (err.status === 404) setLoadError({ kind: "notfound" });
          else if (err.status === 401 || err.status === 403)
            setLoadError({ kind: "unauthorized" });
          else setLoadError({ kind: "generic", message: err.message });
        } else {
          setLoadError({ kind: "generic", message: "Something went wrong." });
        }
      } finally {
        if (active) setLoading(false);
      }
    })();
    return () => {
      active = false;
    };
  }, [workflowId, setNodes, setEdges]);

  const onConnect = useCallback(
    (params: Connection) => setEdges((eds) => addEdge(params, eds)),
    [setEdges],
  );

  const onDragOver = useCallback((event: React.DragEvent) => {
    event.preventDefault();
    event.dataTransfer.dropEffect = "move";
  }, []);

  const onDrop = useCallback(
    (event: React.DragEvent) => {
      event.preventDefault();
      const raw = event.dataTransfer.getData(DRAG_MIME);
      if (!raw) return;

      const { label, rfType, kind } = JSON.parse(raw) as {
        label: string;
        rfType: string;
        kind: NodeKind;
      };

      const position = screenToFlowPosition({
        x: event.clientX,
        y: event.clientY,
      });

      const newNode: Node<NodeData> = {
        id: nextNodeId(),
        type: rfType,
        position,
        data: { label, kind, config: {} },
      };
      setNodes((nds) => nds.concat(newNode));
    },
    [screenToFlowPosition, setNodes],
  );

  const onNodeClick = useCallback(
    (_: React.MouseEvent, node: Node<NodeData>) => {
      setSelectedNodeId(node.id);

      // If a run is/has been active, focus this node's entries in the log.
      const runId = activeRunIdRef.current;
      if (!runId) return;
      setFocusedLogNodeId(node.id);
      setLogCollapsed(false);

      // For a failed node, fetch its full error (WS only carries a summary).
      if (nodeStatusRef.current[node.id] === "failed" && workflowId) {
        const nodeName = node.data.label ?? node.id;
        setErrorDetail({ nodeId: node.id, nodeName, error: "", loading: true });
        api
          .getRun(workflowId, runId)
          .then((detail) => {
            const ne = detail.node_executions.find(
              (x) => x.node_id === node.id,
            );
            setErrorDetail({
              nodeId: node.id,
              nodeName,
              error: ne?.error || "No error detail was recorded for this node.",
            });
          })
          .catch(() => {
            setErrorDetail({
              nodeId: node.id,
              nodeName,
              error: "Failed to load error details.",
            });
          });
      } else {
        setErrorDetail(null);
      }
    },
    [workflowId],
  );
  const onPaneClick = useCallback(() => {
    setSelectedNodeId(null);
    setFocusedLogNodeId(null);
    setErrorDetail(null);
  }, []);

  const handleSaveConfig = useCallback(
    (nodeId: string, config: Record<string, unknown>) => {
      setNodes((nds) =>
        nds.map((n) =>
          n.id === nodeId ? { ...n, data: { ...n.data, config } } : n,
        ),
      );
    },
    [setNodes],
  );

  async function handleSave() {
    if (!name.trim()) {
      showToast("error", "Please enter a workflow name.");
      return;
    }
    setSaving(true);
    const payload = {
      name: name.trim(),
      description: description.trim() || null,
      graph_json: { nodes, edges },
    };
    try {
      if (workflowId) {
        await api.updateWorkflow(workflowId, payload);
        showToast("success", "Workflow saved.");
      } else {
        const created = await api.createWorkflow(payload);
        showToast("success", "Workflow created.");
        router.push(`/workflows/${created.id}`);
      }
    } catch (err) {
      const msg =
        err instanceof ApiError
          ? err.status === 401 || err.status === 403
            ? "You're not authorized. Please sign in."
            : err.message
          : "Save failed. Please try again.";
      showToast("error", msg);
    } finally {
      setSaving(false);
    }
  }

  // Close any live socket when the component unmounts.
  useEffect(() => {
    return () => {
      wsRef.current?.close();
      wsRef.current = null;
    };
  }, []);

  const openRunSocket = useCallback(
    (runId: string) => {
      // Replace any previous connection.
      wsRef.current?.close();

      setWsStatus("connecting");
      const ws = new WebSocket(runEventsWsUrl(runId));
      wsRef.current = ws;

      ws.onopen = () => setWsStatus("connected");

      ws.onmessage = (event) => {
        let data: unknown;
        try {
          data = JSON.parse(event.data);
        } catch {
          return; // ignore non-JSON frames
        }

        const evt = data as {
          type?: string;
          node_id?: string;
          status?: string;
          error?: string;
          output_summary?: unknown;
          retry_count?: number;
          timestamp?: string;
        };
        const ts = evt.timestamp || new Date().toISOString();

        if (evt.type === "node_status" && evt.node_id && evt.status) {
          setNodeStatus(evt.node_id, evt.status);
          appendLog({
            kind: "node",
            nodeId: evt.node_id,
            status: evt.status,
            timestamp: ts,
            summary: summarizeEvent(evt),
            isError: evt.status === "failed",
          });
          return;
        }

        if (evt.type === "run_status" && evt.status) {
          appendLog({
            kind: "run",
            status: evt.status,
            timestamp: ts,
            summary: evt.error,
            isError: evt.status === "failed",
          });
          if (TERMINAL_RUN_STATUSES.has(evt.status)) {
            if (evt.status === "succeeded") {
              showToast("success", "Run succeeded.");
            } else {
              const failed = Object.values(nodeStatusRef.current).filter(
                (s) => s === "failed",
              ).length;
              const suffix = failed
                ? `: ${failed} node${failed === 1 ? "" : "s"} failed`
                : evt.error
                  ? `: ${evt.error}`
                  : "";
              showToast("error", `Run ${evt.status}${suffix}`);
            }
            // Server keeps the socket open until we disconnect, so close it here
            // now that the run is over.
            ws.close(1000, "run complete");
          }
        }
      };

      ws.onerror = () => {
        // onclose fires right after; status is set there.
      };

      ws.onclose = () => {
        setWsStatus("disconnected");
        if (wsRef.current === ws) wsRef.current = null;
      };
    },
    [setNodeStatus, showToast, appendLog],
  );

  // Returning to a run (via ?run=<id>): fetch its current state so already-
  // finished nodes render correctly, then reconnect the socket if it's still
  // going. Runs once per run id (guarded by reconnectHandledRef).
  useEffect(() => {
    if (!workflowId || !runParam || loading || loadError) return;
    if (reconnectHandledRef.current === runParam) return;
    reconnectHandledRef.current = runParam;

    activeRunIdRef.current = runParam;
    let active = true;
    (async () => {
      try {
        const detail = await api.getRun(workflowId, runParam);
        if (!active) return;
        const byId: Record<string, string> = {};
        for (const ne of detail.node_executions) byId[ne.node_id] = ne.status;
        // Nodes without an execution row yet default to pending.
        applyNodeStatuses(byId, "pending");

        // Seed the log with a snapshot of what already happened (live events
        // are gone by the time we return to the page).
        const ordered = [...detail.node_executions].sort((a, b) =>
          (a.started_at ?? "").localeCompare(b.started_at ?? ""),
        );
        const seeded: LogEntry[] = ordered.map((ne) => {
          logIdRef.current += 1;
          return {
            id: logIdRef.current,
            kind: "node",
            nodeId: ne.node_id,
            status: ne.status,
            timestamp: ne.finished_at ?? ne.started_at ?? detail.created_at,
            summary: summarizeExecution(ne),
            isError: ne.status === "failed",
          };
        });
        if (TERMINAL_RUN_STATUSES.has(detail.status)) {
          logIdRef.current += 1;
          seeded.push({
            id: logIdRef.current,
            kind: "run",
            status: detail.status,
            timestamp: detail.finished_at ?? detail.created_at,
            summary: detail.error_message ?? undefined,
            isError: detail.status === "failed",
          });
        }
        setLogEntries(seeded);
        if (seeded.length) setLogCollapsed(false);

        if (!TERMINAL_RUN_STATUSES.has(detail.status)) {
          openRunSocket(runParam);
        }
      } catch {
        // Run may not exist / not authorized — leave the canvas as-is.
      }
    })();
    return () => {
      active = false;
    };
  }, [
    workflowId,
    runParam,
    loading,
    loadError,
    applyNodeStatuses,
    openRunSocket,
  ]);

  async function handleRun() {
    if (!workflowId) return;
    setRunning(true);
    try {
      const run = await api.runWorkflow(workflowId);
      showToast("success", `Run started (${run.id.slice(0, 8)}).`);
      // Reset every node to pending; live events will drive them from here.
      applyNodeStatuses({}, "pending");
      // Fresh run: clear the log and open the drawer.
      activeRunIdRef.current = run.id;
      setLogEntries([]);
      setFocusedLogNodeId(null);
      setErrorDetail(null);
      setLogCollapsed(false);
      // Reflect the active run in the URL so a reload/return can reconnect, and
      // mark it handled so the reconnect effect doesn't double-open the socket.
      reconnectHandledRef.current = run.id;
      router.replace(`/workflows/${workflowId}?run=${run.id}`, { scroll: false });
      if (USE_POLLING) {
        // Inline/serverless execution normally finishes before POST /run
        // returns. Read the persisted result instead of opening a Redis-backed
        // WebSocket that does not exist in the Vercel profile.
        const detail = await api.getRun(workflowId, run.id);
        const byId: Record<string, string> = {};
        for (const ne of detail.node_executions) byId[ne.node_id] = ne.status;
        applyNodeStatuses(byId, "pending");

        const entries: LogEntry[] = detail.node_executions.map((ne) => {
          logIdRef.current += 1;
          return {
            id: logIdRef.current,
            kind: "node",
            nodeId: ne.node_id,
            status: ne.status,
            timestamp: ne.finished_at ?? ne.started_at ?? detail.created_at,
            summary: summarizeExecution(ne),
            isError: ne.status === "failed",
          };
        });
        logIdRef.current += 1;
        entries.push({
          id: logIdRef.current,
          kind: "run",
          status: detail.status,
          timestamp: detail.finished_at ?? detail.created_at,
          summary: detail.error_message ?? undefined,
          isError: detail.status === "failed",
        });
        setLogEntries(entries);
        setWsStatus("idle");
        showToast(
          detail.status === "succeeded" ? "success" : "error",
          `Run ${detail.status}.`,
        );
      } else {
        openRunSocket(run.id);
      }
    } catch (err) {
      const msg =
        err instanceof ApiError
          ? err.status === 401 || err.status === 403
            ? "You're not authorized. Please sign in."
            : err.message
          : "Failed to start run. Please try again.";
      showToast("error", msg);
    } finally {
      setRunning(false);
    }
  }

  const selectedNode = nodes.find((n) => n.id === selectedNodeId) ?? null;
  const nodeNames: Record<string, string> = {};
  for (const n of nodes) nodeNames[n.id] = n.data.label ?? n.id;
  const showLog = logEntries.length > 0 || wsStatus !== "idle";

  if (loading) {
    return (
      <div className="flex h-screen items-center justify-center text-sm text-gray-500">
        Loading workflow…
      </div>
    );
  }

  if (loadError) {
    const { title, body } =
      loadError.kind === "notfound"
        ? { title: "Workflow not found", body: "This workflow doesn't exist or has been removed." }
        : loadError.kind === "unauthorized"
          ? { title: "Not authorized", body: "You don't have access to this workflow. Try signing in." }
          : { title: "Something went wrong", body: loadError.message };
    return (
      <div className="flex h-screen flex-col items-center justify-center gap-3 p-8 text-center">
        <h1 className="text-xl font-semibold text-gray-900">{title}</h1>
        <p className="max-w-md text-sm text-gray-500">{body}</p>
        <div className="mt-2 flex gap-3">
          <Link
            href="/dashboard"
            className="rounded-md border border-gray-300 bg-white px-4 py-2 text-sm font-medium hover:bg-gray-100"
          >
            Back to dashboard
          </Link>
          {loadError.kind === "unauthorized" && (
            <Link
              href="/login"
              className="rounded-md bg-gray-900 px-4 py-2 text-sm font-medium text-white hover:bg-gray-800"
            >
              Sign in
            </Link>
          )}
        </div>
      </div>
    );
  }

  return (
    <div className="flex h-screen w-full flex-col">
      <header className="flex items-center gap-3 border-b border-gray-200 bg-white px-4 py-3">
        <div className="flex flex-1 flex-col gap-1 sm:flex-row sm:items-center sm:gap-3">
          <input
            value={name}
            onChange={(e) => setName(e.target.value)}
            placeholder="Workflow name"
            className="w-full max-w-xs rounded-md border border-gray-300 px-3 py-1.5 text-sm font-medium outline-none focus:border-gray-900 focus:ring-1 focus:ring-gray-900"
          />
          <input
            value={description}
            onChange={(e) => setDescription(e.target.value)}
            placeholder="Description (optional)"
            className="w-full max-w-sm rounded-md border border-gray-300 px-3 py-1.5 text-sm outline-none focus:border-gray-900 focus:ring-1 focus:ring-gray-900"
          />
        </div>
        <span className="hidden text-xs text-gray-400 sm:inline">
          {workflowId ? `#${workflowId.slice(0, 8)}` : "unsaved"}
        </span>
        {wsStatus !== "idle" && (
          <span
            className={`flex items-center gap-1.5 text-xs font-medium ${WS_INDICATOR[wsStatus].text}`}
          >
            <span
              className={`h-2 w-2 rounded-full ${WS_INDICATOR[wsStatus].dot} ${
                wsStatus === "connecting" ? "animate-pulse" : ""
              }`}
            />
            {WS_INDICATOR[wsStatus].label}
          </span>
        )}
        <button
          onClick={handleSave}
          disabled={saving}
          className="rounded-md border border-gray-300 bg-white px-4 py-2 text-sm font-medium text-gray-900 transition hover:bg-gray-100 disabled:opacity-50"
        >
          {saving ? "Saving…" : "Save"}
        </button>
        <button
          onClick={handleRun}
          disabled={running || !workflowId}
          title={workflowId ? "Run this workflow" : "Save the workflow before running"}
          className="rounded-md bg-gray-900 px-4 py-2 text-sm font-medium text-white transition hover:bg-gray-800 disabled:opacity-50"
        >
          {running ? "Starting…" : "Run"}
        </button>
      </header>

      <div className="flex min-h-0 flex-1">
        <Palette />
        <div className="flex min-w-0 flex-1 flex-col bg-gray-50">
          <div className="relative min-h-0 flex-1">
            <ReactFlow
              nodes={nodes}
              edges={edges}
              nodeTypes={nodeTypes}
              onNodesChange={onNodesChange}
              onEdgesChange={onEdgesChange}
              onConnect={onConnect}
              onDrop={onDrop}
              onDragOver={onDragOver}
              onNodeClick={onNodeClick}
              onPaneClick={onPaneClick}
              fitView
              // A larger radius lets you drop a connection near a handle rather
              // than exactly on it, which makes wiring far less fiddly.
              connectionRadius={40}
              proOptions={{ hideAttribution: true }}
            >
              <Background variant={BackgroundVariant.Dots} gap={16} size={1} />
              <Controls />
              <MiniMap pannable zoomable />
            </ReactFlow>

            <NodeConfigPanel
              node={selectedNode}
              onSave={handleSaveConfig}
              onClose={() => setSelectedNodeId(null)}
            />
          </div>

          {showLog && (
            <RunLogPanel
              entries={logEntries}
              nodeNames={nodeNames}
              collapsed={logCollapsed}
              onToggle={() => setLogCollapsed((c) => !c)}
              focusedNodeId={focusedLogNodeId}
              errorDetail={errorDetail}
              onDismissError={() => setErrorDetail(null)}
            />
          )}
        </div>
      </div>

      <Toast toast={toast} />
    </div>
  );
}

export function WorkflowBuilder({ workflowId }: { workflowId?: string }) {
  return (
    <ReactFlowProvider>
      {/* Suspense boundary required for useSearchParams during static render. */}
      <Suspense
        fallback={
          <div className="flex h-screen items-center justify-center text-sm text-gray-500">
            Loading…
          </div>
        }
      >
        <BuilderInner workflowId={workflowId} />
      </Suspense>
    </ReactFlowProvider>
  );
}
