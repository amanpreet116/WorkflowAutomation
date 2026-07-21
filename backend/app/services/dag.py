"""Pure DAG utilities for workflow graphs (React Flow's ``graph_json`` shape).

This module has NO dependency on the database, FastAPI, or any app models — it
operates purely on plain dict/list structures so it can be unit-tested in
isolation and reused anywhere (API validation, the execution engine, etc.).

Expected shape::

    {
        "nodes": [{"id": "n1", "type": "http_request", "data": {"kind": "..."}}],
        "edges": [{"source": "n1", "target": "n2"}],
    }
"""

from __future__ import annotations

from typing import Any

# Node types/kinds allowed to have no incoming edge (they begin a workflow).
# File Upload is a source node: its file is supplied client-side before the run,
# so it legitimately has no incoming edge.
START_NODE_TYPES: frozenset[str] = frozenset(
    {"scheduled_task", "schedule", "trigger", "start", "file_upload"}
)

Graph = dict[str, Any]


class DagValidationError(ValueError):
    """Raised when an operation requires a structurally valid DAG but the graph
    is cyclic or references non-existent nodes."""


def _nodes_edges(graph_json: Graph) -> tuple[list[dict], list[dict]]:
    nodes = graph_json.get("nodes") or []
    edges = graph_json.get("edges") or []
    return list(nodes), list(edges)


def _is_start_node(node: dict) -> bool:
    candidates: set[str] = set()
    node_type = node.get("type")
    if node_type:
        candidates.add(str(node_type).lower())
    data = node.get("data") or {}
    kind = data.get("kind") if isinstance(data, dict) else None
    if kind:
        candidates.add(str(kind).lower())
    return bool(candidates & START_NODE_TYPES)


def _build_adjacency(
    node_ids: set[str],
    edges: list[dict],
) -> tuple[dict[str, set[str]], dict[str, int]]:
    """Build adjacency + indegree from edges whose endpoints both exist.

    Duplicate edges (same source/target) are collapsed so they don't distort
    indegree counts used for level computation.
    """
    adjacency: dict[str, set[str]] = {nid: set() for nid in node_ids}
    indegree: dict[str, int] = {nid: 0 for nid in node_ids}
    seen: set[tuple[str, str]] = set()
    for edge in edges:
        source = edge.get("source")
        target = edge.get("target")
        if source in node_ids and target in node_ids and (source, target) not in seen:
            seen.add((source, target))
            adjacency[source].add(target)
            indegree[target] += 1
    return adjacency, indegree


def _kahn_levels(
    node_ids: set[str],
    adjacency: dict[str, set[str]],
    indegree: dict[str, int],
) -> tuple[list[list[str]], set[str]]:
    """Kahn's algorithm, grouped into levels.

    Returns ``(levels, remaining)`` where ``remaining`` is non-empty only if a
    cycle prevented some nodes from being ordered.
    """
    indegree = dict(indegree)
    remaining = set(node_ids)
    levels: list[list[str]] = []

    current = sorted(nid for nid in node_ids if indegree[nid] == 0)
    while current:
        levels.append(current)
        next_zero: list[str] = []
        for node in current:
            remaining.discard(node)
            for neighbor in sorted(adjacency[node]):
                indegree[neighbor] -= 1
                if indegree[neighbor] == 0:
                    next_zero.append(neighbor)
        current = sorted(next_zero)

    return levels, remaining


def validate_dag(graph_json: Graph) -> list[str]:
    """Validate a workflow graph. Returns a list of error messages (empty = valid).

    Checks:
      * edges referencing node ids that don't exist,
      * duplicate node ids,
      * orphan nodes (no incoming AND no outgoing edges),
      * non-start nodes with no incoming edge (unreachable),
      * cycles.
    """
    errors: list[str] = []
    nodes, edges = _nodes_edges(graph_json)

    # Duplicate ids would corrupt any id-keyed structure.
    seen_ids: set[str] = set()
    duplicate_ids: set[str] = set()
    for node in nodes:
        nid = node.get("id")
        if nid in seen_ids:
            duplicate_ids.add(nid)
        seen_ids.add(nid)
    for dup in sorted(duplicate_ids):
        errors.append(f"Duplicate node id '{dup}'.")

    node_ids = seen_ids

    # Edges must reference existing nodes.
    for edge in edges:
        source = edge.get("source")
        target = edge.get("target")
        if source not in node_ids:
            errors.append(f"Edge references non-existent source node '{source}'.")
        if target not in node_ids:
            errors.append(f"Edge references non-existent target node '{target}'.")

    adjacency, indegree = _build_adjacency(node_ids, edges)

    # Connectivity checks.
    for node in nodes:
        nid = node.get("id")
        has_incoming = indegree.get(nid, 0) > 0
        has_outgoing = len(adjacency.get(nid, ())) > 0
        if not has_incoming and not has_outgoing:
            errors.append(
                f"Node '{nid}' is an orphan (no incoming or outgoing edges)."
            )
        elif not has_incoming and not _is_start_node(node):
            errors.append(
                f"Node '{nid}' has no incoming edge and is not a start node."
            )

    # Cycle detection.
    _, remaining = _kahn_levels(node_ids, adjacency, indegree)
    if remaining:
        offending = ", ".join(sorted(remaining))
        errors.append(f"Cycle detected involving nodes: {offending}.")

    return errors


def topological_sort(graph_json: Graph) -> list[list[str]]:
    """Group node ids into execution levels.

    Level 0 = nodes with no dependencies (may run in parallel); level N depends
    only on nodes in levels < N.

    Raises:
        DagValidationError: if an edge references a non-existent node or the
            graph contains a cycle (i.e. no valid ordering exists).
    """
    nodes, edges = _nodes_edges(graph_json)
    node_ids = {node.get("id") for node in nodes}

    for edge in edges:
        source = edge.get("source")
        target = edge.get("target")
        if source not in node_ids or target not in node_ids:
            raise DagValidationError(
                f"Edge references a non-existent node: {source!r} -> {target!r}."
            )

    adjacency, indegree = _build_adjacency(node_ids, edges)
    levels, remaining = _kahn_levels(node_ids, adjacency, indegree)
    if remaining:
        offending = ", ".join(sorted(remaining))
        raise DagValidationError(
            f"Graph contains a cycle; cannot sort. Nodes involved: {offending}."
        )
    return levels
