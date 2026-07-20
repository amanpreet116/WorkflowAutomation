import pytest

from app.services.dag import (
    DagValidationError,
    topological_sort,
    validate_dag,
)


def _node(node_id: str, kind: str = "http_request") -> dict:
    return {"id": node_id, "type": "default", "data": {"kind": kind}}


def _start_node(node_id: str) -> dict:
    return {"id": node_id, "type": "default", "data": {"kind": "scheduled_task"}}


def _edge(source: str, target: str) -> dict:
    return {"id": f"{source}->{target}", "source": source, "target": target}


# --------------------------------------------------------------------------
# Valid: linear chain  start -> b -> c
# --------------------------------------------------------------------------
def test_valid_linear_chain():
    graph = {
        "nodes": [_start_node("a"), _node("b"), _node("c")],
        "edges": [_edge("a", "b"), _edge("b", "c")],
    }
    assert validate_dag(graph) == []
    assert topological_sort(graph) == [["a"], ["b"], ["c"]]


# --------------------------------------------------------------------------
# Valid: parallel branches that later join
#   start -> b, start -> c, b -> d, c -> d
# --------------------------------------------------------------------------
def test_valid_parallel_branches_join():
    graph = {
        "nodes": [_start_node("start"), _node("b"), _node("c"), _node("d")],
        "edges": [
            _edge("start", "b"),
            _edge("start", "c"),
            _edge("b", "d"),
            _edge("c", "d"),
        ],
    }
    assert validate_dag(graph) == []

    levels = topological_sort(graph)
    assert levels[0] == ["start"]
    assert levels[1] == ["b", "c"]  # parallel level
    assert levels[2] == ["d"]  # join


# --------------------------------------------------------------------------
# Invalid: cycle  a -> b -> c -> a
# --------------------------------------------------------------------------
def test_cycle_fails_validation():
    graph = {
        "nodes": [_start_node("a"), _node("b"), _node("c")],
        "edges": [_edge("a", "b"), _edge("b", "c"), _edge("c", "a")],
    }
    errors = validate_dag(graph)
    assert errors
    assert any("cycle" in e.lower() for e in errors)


def test_cycle_topological_sort_raises():
    graph = {
        "nodes": [_node("a"), _node("b")],
        "edges": [_edge("a", "b"), _edge("b", "a")],
    }
    with pytest.raises(DagValidationError):
        topological_sort(graph)


# --------------------------------------------------------------------------
# Invalid: orphan node (disconnected from everything)
# --------------------------------------------------------------------------
def test_orphan_node_fails_validation():
    graph = {
        "nodes": [_start_node("a"), _node("b"), _node("orphan")],
        "edges": [_edge("a", "b")],
    }
    errors = validate_dag(graph)
    assert errors
    assert any("orphan" in e.lower() and "orphan" in e for e in errors)


# --------------------------------------------------------------------------
# Extra coverage
# --------------------------------------------------------------------------
def test_edge_referencing_missing_node_fails_validation():
    graph = {
        "nodes": [_start_node("a"), _node("b")],
        "edges": [_edge("a", "b"), _edge("b", "ghost")],
    }
    errors = validate_dag(graph)
    assert any("non-existent" in e and "ghost" in e for e in errors)


def test_topological_sort_raises_on_dangling_edge():
    graph = {
        "nodes": [_node("a")],
        "edges": [_edge("a", "ghost")],
    }
    with pytest.raises(DagValidationError):
        topological_sort(graph)


def test_non_start_source_without_incoming_is_flagged():
    # "a" is a non-start node with no incoming edge -> unreachable.
    graph = {
        "nodes": [_node("a"), _node("b")],
        "edges": [_edge("a", "b")],
    }
    errors = validate_dag(graph)
    assert any("no incoming edge" in e for e in errors)


def test_start_node_without_incoming_is_ok():
    graph = {
        "nodes": [_start_node("a"), _node("b")],
        "edges": [_edge("a", "b")],
    }
    assert validate_dag(graph) == []


def test_empty_graph_is_valid():
    assert validate_dag({"nodes": [], "edges": []}) == []
    assert topological_sort({"nodes": [], "edges": []}) == []


def test_duplicate_node_ids_flagged():
    graph = {
        "nodes": [_start_node("a"), _node("a")],
        "edges": [],
    }
    errors = validate_dag(graph)
    assert any("duplicate" in e.lower() for e in errors)


def test_diamond_then_fan_out_levels():
    # a -> b, a -> c, b -> d, c -> d, d -> e, d -> f
    graph = {
        "nodes": [
            _start_node("a"),
            _node("b"),
            _node("c"),
            _node("d"),
            _node("e"),
            _node("f"),
        ],
        "edges": [
            _edge("a", "b"),
            _edge("a", "c"),
            _edge("b", "d"),
            _edge("c", "d"),
            _edge("d", "e"),
            _edge("d", "f"),
        ],
    }
    assert validate_dag(graph) == []
    levels = topological_sort(graph)
    assert levels == [["a"], ["b", "c"], ["d"], ["e", "f"]]
