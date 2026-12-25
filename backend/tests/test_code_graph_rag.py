from __future__ import annotations

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from backend.app.rag.code_graph import CodeGraph
from backend.app.rag.code_retriever import CodeRetriever
from backend.app.rag.diagnosis import RepositoryDiagnosisEngine
from backend.app.rag.repository_indexer import RepositoryIndexer
from backend.app.services.persistence_service import PersistenceService
from backend.app.services.repository_service import RepositoryService

SAMPLE_CHECKOUT_FILES = [
    {
        "file_path": "e2e/checkout.spec.ts",
        "content": (
            "import { test } from '@playwright/test';\n\n"
            "test('user submits checkout order', async ({ page }) => {\n"
            "  await page.goto('/checkout');\n"
            "  await page.locator('#legacy_pay_v1').click();\n"
            "});\n"
        ),
    },
    {
        "file_path": "frontend/app/checkout/page.tsx",
        "content": (
            "import CheckoutButton from '../../components/CheckoutButton';\n\n"
            "export default function CheckoutPage() {\n"
            "  return (\n"
            "    <main>\n"
            "      <h1>Checkout</h1>\n"
            "      <CheckoutButton />\n"
            "    </main>\n"
            "  );\n"
            "}\n"
        ),
    },
    {
        "file_path": "frontend/components/CheckoutButton.tsx",
        "content": (
            "export default function CheckoutButton() {\n"
            "  async function submitOrder() {\n"
            "    await fetch('/api/orders', { method: 'POST' });\n"
            "  }\n"
            "  return (\n"
            "    <button aria-label=\"Complete Purchase\" onClick={submitOrder}>\n"
            "      Pay Now\n"
            "    </button>\n"
            "  );\n"
            "}\n"
        ),
    },
    {
        "file_path": "backend/app/api/orders.py",
        "content": (
            "from fastapi import APIRouter\n\n"
            "router = APIRouter(prefix=\"/api/orders\")\n\n"
            "@router.post(\"\")\n"
            "def create_order():\n"
            "    return {\"status\": \"created\"}\n"
        ),
    },
]


def _make_indexed_store(repo_id: str = "repo-graph-1", files: list[dict[str, str]] | None = None):
    persistence = PersistenceService(enable_db=False)
    indexer = RepositoryIndexer(persistence=persistence)
    result = indexer.index_files(repo_id=repo_id, files=files or SAMPLE_CHECKOUT_FILES)
    return persistence, result


def test_code_graph_construction_nodes_and_edges():
    persistence, idx = _make_indexed_store()
    graph_data = persistence.get_repo_graph("repo-graph-1")
    assert graph_data is not None

    graph = CodeGraph.model_validate(graph_data)
    assert idx.graph_nodes_count == graph.node_count
    assert idx.graph_edges_count == graph.edge_count

    node_types = {node.node_type for node in graph.nodes.values()}
    assert {"test_spec", "ui_component", "api_route", "selector", "route_path"}.issubset(node_types)

    edge_types = {edge.edge_type for edge in graph.edges}
    assert {"IMPORTS", "TESTS_SELECTOR", "DEFINES_SELECTOR", "CALLS_API", "EXPOSES_ROUTE"}.issubset(edge_types)


def test_graph_rag_2hop_recovers_renamed_selector_component_and_api():
    persistence, _ = _make_indexed_store()
    retriever = CodeRetriever(persistence=persistence)
    engine = RepositoryDiagnosisEngine(retriever=retriever, persistence=persistence)

    chunks = retriever.retrieve(
        repo_id="repo-graph-1",
        failed_selector="#legacy_pay_v1",
        target_url="https://shop.test/checkout",
        top_k=6,
        use_graph_expansion=True,
    )
    assert chunks
    assert chunks[0].file_path == "e2e/checkout.spec.ts"

    by_file = {c.file_path: c for c in chunks}
    assert by_file["frontend/app/checkout/page.tsx"].graph_hops == 1
    assert by_file["frontend/components/CheckoutButton.tsx"].graph_hops == 2
    assert by_file["backend/app/api/orders.py"].graph_hops == 3
    assert by_file["backend/app/api/orders.py"].score < by_file["frontend/components/CheckoutButton.tsx"].score

    no_graph_chunks = retriever.retrieve(
        repo_id="repo-graph-1",
        failed_selector="#legacy_pay_v1",
        target_url="https://shop.test/checkout",
        top_k=6,
        use_graph_expansion=False,
    )
    no_graph_by_file = {c.file_path: c for c in no_graph_chunks}
    assert no_graph_by_file["backend/app/api/orders.py"].graph_hops is None
    assert no_graph_by_file["backend/app/api/orders.py"].score == 0.0

    diag = engine.diagnose_failure(
        repo_id="repo-graph-1",
        evidence={
            "failure_id": "FAIL-GRAPH-1",
            "failed_selector": "#legacy_pay_v1",
            "target_url": "https://shop.test/checkout",
            "action_description": "Click submit button",
            "error_message": "Timeout waiting for #legacy_pay_v1",
        },
        top_k=6,
    )
    assert diag.suspected_source_file is not None
    assert diag.suspected_source_file.startswith("frontend/components/CheckoutButton.tsx:")
    assert diag.inferred_aria_role == "button"
    assert diag.inferred_accessible_name == "Complete Purchase"
    assert diag.graph_hops_used >= 1
    assert diag.graph_trace


def test_graph_rag_2hop_http_500_correlates_backend_api_route():
    persistence, _ = _make_indexed_store()
    retriever = CodeRetriever(persistence=persistence)
    engine = RepositoryDiagnosisEngine(retriever=retriever, persistence=persistence)

    diag = engine.diagnose_failure(
        repo_id="repo-graph-1",
        evidence={
            "failure_id": "FAIL-GRAPH-500",
            "failed_selector": "#legacy_pay_v1",
            "target_url": "https://shop.test/checkout",
            "http_status": 500,
            "error_message": "Internal Server Error",
        },
        top_k=6,
    )
    assert diag.suspected_source_file is not None
    assert diag.suspected_source_file.startswith("backend/app/api/orders.py:")
    assert "HTTP 500" in diag.code_root_cause
    assert "backend route handler" in diag.code_root_cause


def test_code_graph_handles_import_cycles_and_repo_cleanup():
    cyclic_files = [
        {"file_path": "src/a.ts", "content": "import { b } from './b';\nexport const a = () => b;\n"},
        {"file_path": "src/b.ts", "content": "import { a } from './a';\nexport const b = () => a;\n"},
    ]
    persistence, _ = _make_indexed_store(repo_id="repo-cycle", files=cyclic_files)
    graph = CodeGraph.model_validate(persistence.get_repo_graph("repo-cycle"))

    expanded = graph.expand(seed_files=["src/a.ts"], max_hops=2)
    assert [e.file_path for e in expanded] == ["src/b.ts"]
    assert expanded[0].hop_distance == 1

    persistence.delete_repository("repo-cycle")
    assert persistence.get_repo_graph("repo-cycle") is None


def test_repository_service_surfaces_graph_counts():
    persistence = PersistenceService(enable_db=False)
    service = RepositoryService(persistence=persistence)
    repo = service.connect_repository(repo_url="https://github.com/acme/shop")
    updated, idx = service.index_repository(repo["id"], inline_files=SAMPLE_CHECKOUT_FILES)

    summary = updated["index_summary"]
    assert summary["graph_nodes_count"] == idx.graph_nodes_count
    assert summary["graph_edges_count"] == idx.graph_edges_count
    assert summary["graph_nodes_count"] > 0
    assert summary["graph_edges_count"] > 0


if __name__ == "__main__":
    test_code_graph_construction_nodes_and_edges()
    test_graph_rag_2hop_recovers_renamed_selector_component_and_api()
    test_graph_rag_2hop_http_500_correlates_backend_api_route()
    test_code_graph_handles_import_cycles_and_repo_cleanup()
    test_repository_service_surfaces_graph_counts()
    print("OK: 5/5 code graph RAG tests passed")
