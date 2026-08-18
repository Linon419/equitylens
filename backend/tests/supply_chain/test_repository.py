from datetime import UTC, datetime, timedelta

import pytest
from sqlmodel import Session, func, select

from app.models.company_model import Company
from app.models.supply_chain_model import (
    GraphEdgeCitation,
    GraphOfficialSource,
    SupplyChainGraphEdge,
    SupplyChainGraphNode,
    SupplyChainGraphSnapshot,
)
from app.supply_chain._pipeline_stages import fallback_localization
from app.supply_chain.repository import (
    CreateWorkingSnapshotCommand,
    GraphPublicationError,
    GraphVersionConflict,
    GraphVersionKey,
    PublishGraphCommand,
    PublishPreviewCommand,
    SqlSupplyChainGraphRepository,
)
from app.supply_chain.schemas import (
    AcceptedGraph,
    GraphLocalization,
    OfficialSourceDocument,
)

NOW = datetime(2026, 7, 14, 12, tzinfo=UTC)


def working_command(
    company: Company,
    sources: list[OfficialSourceDocument],
    *,
    fingerprint: str = "a" * 64,
) -> CreateWorkingSnapshotCommand:
    assert company.id is not None
    return CreateWorkingSnapshotCommand(
        company_id=company.id,
        sources=sources,
        source_fingerprint=fingerprint,
        schema_version="supply-chain-graph.v1",
        prompt_version="supply-chain-graph.2026-07-14",
        model_id="gpt-5-mini",
        now=NOW,
    )


def publish_command(
    snapshot_id,
    graph: AcceptedGraph,
    localization: GraphLocalization,
    *,
    now: datetime = NOW,
) -> PublishGraphCommand:
    return PublishGraphCommand(
        snapshot_id=snapshot_id,
        graph=graph,
        localization=localization,
        now=now,
    )


def test_working_snapshot_persists_sources_and_resumable_stages(
    session: Session,
    company: Company,
    source_documents: list[OfficialSourceDocument],
    accepted_graph: AcceptedGraph,
) -> None:
    repository = SqlSupplyChainGraphRepository(session)
    working = repository.create_working_snapshot(
        working_command(company, source_documents)
    )
    repository.save_stage(
        working.id,
        stage="extracted",
        payload=accepted_graph,
    )

    assert working.status == "drafted"
    assert repository.load_stage(working.id, stage="extracted") == (
        accepted_graph.model_dump(mode="json")
    )
    assert repository.latest_public(company.id) is None
    assert session.exec(select(func.count(GraphOfficialSource.id))).one() == 4


def test_publish_writes_normalized_graph_and_citations_atomically(
    session: Session,
    company: Company,
    source_documents: list[OfficialSourceDocument],
    accepted_graph: AcceptedGraph,
    graph_localization: GraphLocalization,
) -> None:
    repository = SqlSupplyChainGraphRepository(session)
    working = repository.create_working_snapshot(
        working_command(company, source_documents)
    )

    snapshot = repository.publish(
        publish_command(working.id, accepted_graph, graph_localization)
    )
    persisted = repository.load_public(snapshot.id)

    assert snapshot.status == "completed"
    assert snapshot.node_count == len(accepted_graph.accepted_nodes)
    assert snapshot.edge_count == (
        len(accepted_graph.public_edges) + len(accepted_graph.potential_edges)
    )
    assert len(persisted.nodes) == snapshot.node_count
    assert len(persisted.edges) == snapshot.edge_count
    assert persisted.citations
    node_ids = {node.id for node in persisted.nodes}
    assert all(
        {edge.source_node_id, edge.target_node_id} <= node_ids
        for edge in persisted.edges
    )
    assert snapshot.content_en["internal_edges"]
    assert snapshot.content_en["rejected_edges"]
    assert snapshot.content_zh["internal_edges"]


def test_preview_publishes_pending_potential_edges_then_replaces_same_snapshot(
    session: Session,
    company: Company,
    source_documents: list[OfficialSourceDocument],
    accepted_graph: AcceptedGraph,
    graph_localization: GraphLocalization,
) -> None:
    repository = SqlSupplyChainGraphRepository(session)
    working = repository.create_working_snapshot(
        working_command(company, source_documents)
    )
    preview_graph = accepted_graph.model_copy(
        update={
            "status": "insufficient_evidence",
            "public_edges": [],
            "potential_edges": [
                edge.model_copy(update={"evidence_status": "potential"})
                for edge in [
                    *accepted_graph.public_edges,
                    *accepted_graph.potential_edges,
                ]
            ],
            "reason_codes": ["BACKGROUND_VERIFICATION_PENDING"],
        }
    )

    preview = repository.publish_preview(
        PublishPreviewCommand(
            snapshot_id=working.id,
            graph=preview_graph,
            localization=fallback_localization(preview_graph),
            now=NOW,
        )
    )

    assert preview.id == working.id
    assert preview.status == "insufficient_evidence"
    assert preview.content_en["enrichment_status"] == "pending"
    assert preview.content_zh["enrichment_status"] == "pending"
    assert preview.verified_at is None
    assert all(
        edge.evidence_status == "potential"
        for edge in repository.load_public(preview.id).edges
    )

    enriched = repository.replace_pending(
        PublishGraphCommand(
            snapshot_id=preview.id,
            graph=accepted_graph,
            localization=graph_localization,
            now=NOW,
        )
    )

    assert enriched.id == preview.id
    assert enriched.content_en["enrichment_status"] == "complete"
    assert enriched.content_zh["enrichment_status"] == "complete"
    assert enriched.verified_at is not None
    assert enriched.verified_at.replace(tzinfo=UTC) == NOW
    assert enriched.edge_count == len(accepted_graph.public_edges) + len(
        accepted_graph.potential_edges
    )


def test_failed_pending_replacement_leaves_preview_readable(
    session: Session,
    company: Company,
    source_documents: list[OfficialSourceDocument],
    accepted_graph: AcceptedGraph,
    graph_localization: GraphLocalization,
) -> None:
    repository = SqlSupplyChainGraphRepository(session)
    working = repository.create_working_snapshot(
        working_command(company, source_documents)
    )
    preview_graph = accepted_graph.model_copy(
        update={
            "status": "insufficient_evidence",
            "public_edges": [],
            "potential_edges": [
                edge.model_copy(update={"evidence_status": "potential"})
                for edge in [
                    *accepted_graph.public_edges,
                    *accepted_graph.potential_edges,
                ]
            ],
        }
    )
    preview = repository.publish_preview(
        PublishPreviewCommand(
            snapshot_id=working.id,
            graph=preview_graph,
            localization=fallback_localization(preview_graph),
            now=NOW,
        )
    )
    original_edge_count = session.exec(
        select(func.count(SupplyChainGraphEdge.id)).where(
            SupplyChainGraphEdge.snapshot_id == preview.id
        )
    ).one()

    original_writer = repository._write_graph_rows

    def fail_writer(*args, **kwargs):
        raise RuntimeError("injected enrichment failure")

    repository._write_graph_rows = fail_writer
    with pytest.raises(
        GraphPublicationError,
        match="GRAPH_ENRICHMENT_REPLACEMENT_FAILED",
    ):
        repository.replace_pending(
            PublishGraphCommand(
                snapshot_id=preview.id,
                graph=accepted_graph,
                localization=graph_localization,
                now=NOW,
            )
        )
    repository._write_graph_rows = original_writer

    session.refresh(preview)
    assert preview.status == "insufficient_evidence"
    assert preview.content_en["enrichment_status"] == "pending"
    assert session.exec(
        select(func.count(SupplyChainGraphEdge.id)).where(
            SupplyChainGraphEdge.snapshot_id == preview.id
        )
    ).one() == original_edge_count


def test_finalize_pending_preview_preserves_rows_and_closes_enrichment(
    session: Session,
    company: Company,
    source_documents: list[OfficialSourceDocument],
    accepted_graph: AcceptedGraph,
) -> None:
    repository = SqlSupplyChainGraphRepository(session)
    working = repository.create_working_snapshot(
        working_command(company, source_documents)
    )
    preview_graph = accepted_graph.model_copy(
        update={
            "status": "insufficient_evidence",
            "public_edges": [],
            "potential_edges": [
                edge.model_copy(update={"evidence_status": "potential"})
                for edge in [
                    *accepted_graph.public_edges,
                    *accepted_graph.potential_edges,
                ]
            ],
        }
    )
    preview = repository.publish_preview(
        PublishPreviewCommand(
            snapshot_id=working.id,
            graph=preview_graph,
            localization=fallback_localization(preview_graph),
            now=NOW,
        )
    )
    edge_count = preview.edge_count

    finalized = repository.finalize_pending_preview(
        preview.id,
        now=NOW + timedelta(minutes=15),
        reason_code="BACKGROUND_VERIFICATION_FAILED",
    )

    assert finalized.status == "insufficient_evidence"
    assert finalized.edge_count == edge_count
    assert finalized.verified_at is None
    assert finalized.content_en["enrichment_status"] == "complete"
    assert finalized.content_zh["enrichment_status"] == "complete"
    assert "BACKGROUND_VERIFICATION_FAILED" in finalized.content_en["reason_codes"]
    assert "BACKGROUND_VERIFICATION_FAILED" in finalized.content_zh["reason_codes"]


def test_failed_publication_keeps_previous_snapshot_readable(
    session: Session,
    company: Company,
    source_documents: list[OfficialSourceDocument],
    accepted_graph: AcceptedGraph,
    graph_localization: GraphLocalization,
) -> None:
    repository = SqlSupplyChainGraphRepository(session)
    previous = repository.create_working_snapshot(
        working_command(company, source_documents)
    )
    repository.publish(publish_command(previous.id, accepted_graph, graph_localization))
    working = repository.create_working_snapshot(
        working_command(company, source_documents, fingerprint="b" * 64)
    )
    graph_payload = accepted_graph.model_dump()
    graph_payload["accepted_nodes"][0]["company_id"] = 999
    invalid_graph = AcceptedGraph.model_validate(graph_payload)
    localization_payload = graph_localization.model_dump()
    localization_payload["nodes"][0]["company_id"] = 999
    invalid_localization = GraphLocalization.model_validate(localization_payload)

    with pytest.raises(GraphPublicationError):
        repository.publish(
            publish_command(working.id, invalid_graph, invalid_localization)
        )

    latest = repository.latest_public(company.id)
    assert latest is not None
    assert latest.id == previous.id
    assert session.get(SupplyChainGraphSnapshot, working.id).status == "drafted"
    assert (
        session.exec(
            select(func.count(SupplyChainGraphNode.id)).where(
                SupplyChainGraphNode.snapshot_id == working.id
            )
        ).one()
        == 0
    )


def test_version_key_is_unique_and_queryable(
    session: Session,
    company: Company,
    source_documents: list[OfficialSourceDocument],
) -> None:
    repository = SqlSupplyChainGraphRepository(session)
    command = working_command(company, source_documents)
    working = repository.create_working_snapshot(command)
    key = GraphVersionKey(
        company_id=command.company_id,
        source_fingerprint=command.source_fingerprint,
        schema_version=command.schema_version,
        prompt_version=command.prompt_version,
        model_id=command.model_id,
    )

    assert repository.find_by_version_key(key).id == working.id
    with pytest.raises(GraphVersionConflict):
        repository.create_working_snapshot(command)


def test_source_content_hashes_are_deduplicated_with_all_keys_indexed(
    session: Session,
    company: Company,
    source_documents: list[OfficialSourceDocument],
    accepted_graph: AcceptedGraph,
    graph_localization: GraphLocalization,
) -> None:
    duplicate = source_documents[0].model_copy(
        update={
            "source_id": "apple-2025-10k-copy",
            "source_key": "source:apple-2025-10k-copy",
        }
    )
    repository = SqlSupplyChainGraphRepository(session)

    working = repository.create_working_snapshot(
        working_command(company, [*source_documents, duplicate])
    )

    rows = session.exec(
        select(GraphOfficialSource).where(GraphOfficialSource.snapshot_id == working.id)
    ).all()
    index = working.content_en["source_index"]
    assert len(rows) == len(source_documents)
    assert len(index) == len(source_documents) + 1
    assert len({item["database_id"] for item in index}) == len(source_documents)

    snapshot = repository.publish(
        publish_command(working.id, accepted_graph, graph_localization)
    )
    persisted = repository.load_public(snapshot.id)
    assert {citation.source_id for citation in persisted.citations} <= {
        source.id for source in persisted.sources
    }


def test_missing_source_mapping_rolls_back_all_normalized_rows(
    session: Session,
    company: Company,
    source_documents: list[OfficialSourceDocument],
    accepted_graph: AcceptedGraph,
    graph_localization: GraphLocalization,
) -> None:
    repository = SqlSupplyChainGraphRepository(session)
    working = repository.create_working_snapshot(
        working_command(company, source_documents[:1])
    )

    with pytest.raises(GraphPublicationError) as error:
        repository.publish(
            publish_command(working.id, accepted_graph, graph_localization)
        )

    assert error.value.code == "GRAPH_SOURCE_MAPPING_MISSING"
    assert session.get(SupplyChainGraphSnapshot, working.id).status == "drafted"
    assert (
        session.exec(
            select(func.count(SupplyChainGraphNode.id)).where(
                SupplyChainGraphNode.snapshot_id == working.id
            )
        ).one()
        == 0
    )


def test_terminal_snapshot_is_immutable(
    session: Session,
    company: Company,
    source_documents: list[OfficialSourceDocument],
    accepted_graph: AcceptedGraph,
    graph_localization: GraphLocalization,
) -> None:
    repository = SqlSupplyChainGraphRepository(session)
    working = repository.create_working_snapshot(
        working_command(company, source_documents)
    )
    repository.publish(publish_command(working.id, accepted_graph, graph_localization))

    with pytest.raises(GraphPublicationError):
        repository.save_stage(working.id, stage="verified", payload=accepted_graph)
    with pytest.raises(GraphPublicationError):
        repository.publish(
            publish_command(working.id, accepted_graph, graph_localization)
        )

    assert (
        session.exec(
            select(func.count(SupplyChainGraphEdge.id)).where(
                SupplyChainGraphEdge.snapshot_id == working.id
            )
        ).one()
        == working.edge_count
    )
    assert (
        session.exec(
            select(func.count(GraphEdgeCitation.id)).where(
                GraphEdgeCitation.snapshot_id == working.id
            )
        ).one()
        > 0
    )


def test_insufficient_evidence_snapshot_is_public_terminal_state(
    session: Session,
    company: Company,
    source_documents: list[OfficialSourceDocument],
    accepted_graph: AcceptedGraph,
    graph_localization: GraphLocalization,
) -> None:
    repository = SqlSupplyChainGraphRepository(session)
    working = repository.create_working_snapshot(
        working_command(company, source_documents)
    )
    graph = accepted_graph.model_copy(update={"status": "insufficient_evidence"})

    snapshot = repository.publish(
        publish_command(working.id, graph, graph_localization)
    )

    assert snapshot.status == "insufficient_evidence"
    assert repository.latest_public(company.id).id == snapshot.id


def test_latest_public_prefers_newer_pending_or_insufficient_snapshot(
    session: Session,
    company: Company,
    source_documents: list[OfficialSourceDocument],
    accepted_graph: AcceptedGraph,
    graph_localization: GraphLocalization,
) -> None:
    repository = SqlSupplyChainGraphRepository(session)
    completed = repository.create_working_snapshot(
        working_command(company, source_documents)
    )
    repository.publish(
        publish_command(completed.id, accepted_graph, graph_localization)
    )
    weaker = repository.create_working_snapshot(
        working_command(company, source_documents, fingerprint="b" * 64)
    )
    insufficient = accepted_graph.model_copy(
        update={"status": "insufficient_evidence"}
    )
    repository.publish(
        publish_command(
            weaker.id,
            insufficient,
            graph_localization,
            now=NOW + timedelta(minutes=5),
        )
    )

    current = repository.latest_public(company.id)

    assert current is not None
    assert current.id == weaker.id
