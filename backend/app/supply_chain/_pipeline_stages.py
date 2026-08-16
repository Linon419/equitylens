from pydantic import ValidationError

from app.models.supply_chain_model import SupplyChainGraphSnapshot
from app.supply_chain.pipeline_types import SupplyChainPipelineServices
from app.supply_chain.schemas import (
    AcceptedGraph,
    CompanyIdentity,
    EdgeVerification,
    GraphDraft,
    GraphLocalization,
    GraphVerification,
    OfficialSourceDocument,
)
from app.supply_chain.validator import (
    GraphLocalizationError,
    validate_localization,
)


class SupplyChainStageRunner:
    def __init__(self, services: SupplyChainPipelineServices) -> None:
        self._services = services

    async def draft(
        self,
        snapshot: SupplyChainGraphSnapshot,
        company: CompanyIdentity,
        sources: list[OfficialSourceDocument],
    ) -> GraphDraft:
        stored = self._services.repository.load_stage(snapshot.id, stage="draft")
        if stored is not None:
            return GraphDraft.model_validate(stored)
        draft = await self._services.agent.extract_graph(
            company=company,
            sources=sources,
        )
        self._services.repository.save_stage(
            snapshot.id,
            stage="draft",
            payload=draft,
        )
        return draft

    async def resolved_draft(
        self,
        snapshot: SupplyChainGraphSnapshot,
        draft: GraphDraft,
    ) -> GraphDraft:
        stored = self._services.repository.load_stage(snapshot.id, stage="resolved")
        if stored is not None:
            return GraphDraft.model_validate(stored)
        resolved = await self._services.resolver.resolve_draft(draft)
        self._services.repository.save_stage(
            snapshot.id,
            stage="resolved",
            payload=resolved,
        )
        return resolved

    async def verification(
        self,
        snapshot: SupplyChainGraphSnapshot,
        draft: GraphDraft,
        sources: list[OfficialSourceDocument],
    ) -> GraphVerification:
        stored = self._services.repository.load_stage(
            snapshot.id,
            stage="verification",
        )
        if stored is not None:
            return GraphVerification.model_validate(stored)
        verification = await self._services.agent.verify_graph(
            draft=draft,
            sources=sources,
        )
        self._services.repository.save_stage(
            snapshot.id,
            stage="verification",
            payload=verification,
        )
        return verification

    def accepted_graph(
        self,
        snapshot: SupplyChainGraphSnapshot,
        draft: GraphDraft,
        verification: GraphVerification,
        sources: list[OfficialSourceDocument],
        *,
        stage: str = "accepted",
    ) -> AcceptedGraph:
        stored = self._services.repository.load_stage(snapshot.id, stage=stage)
        if stored is not None:
            return AcceptedGraph.model_validate(stored)
        accepted = self._services.validator(
            draft=draft,
            verification=verification,
            sources=sources,
            min_nodes=self._services.min_nodes,
            max_nodes=self._services.max_nodes,
            evidence_threshold=self._services.evidence_threshold,
        )
        self._services.repository.save_stage(snapshot.id, stage=stage, payload=accepted)
        return accepted

    async def localization(
        self,
        snapshot: SupplyChainGraphSnapshot,
        graph: AcceptedGraph,
        *,
        stage: str = "localization",
        allow_fallback: bool = False,
    ) -> GraphLocalization:
        stored = self._services.repository.load_stage(
            snapshot.id,
            stage=stage,
        )
        if stored is not None:
            try:
                localization = GraphLocalization.model_validate(stored)
                return validate_localization(
                    graph=graph,
                    localization=localization,
                    allow_english_fallback=allow_fallback,
                )
            except (GraphLocalizationError, ValidationError):
                pass
        if allow_fallback:
            localization = fallback_localization(graph)
        else:
            localization = await self._services.agent.localize_graph(
                graph=graph,
                locale="zh",
            )
        localization = validate_localization(
            graph=graph,
            localization=localization,
            allow_english_fallback=allow_fallback,
        )
        self._services.repository.save_stage(
            snapshot.id,
            stage=stage,
            payload=localization,
        )
        return localization

    async def enrichment_verification(
        self,
        snapshot: SupplyChainGraphSnapshot,
        draft: GraphDraft,
        sources: list[OfficialSourceDocument],
    ) -> GraphVerification:
        stored = self._services.repository.load_stage(
            snapshot.id,
            stage="enrichment_verification",
        )
        if stored is not None:
            return GraphVerification.model_validate(stored)
        verification = await self._services.agent.verify_graph(
            draft=draft,
            sources=sources,
        )
        self._services.repository.save_stage(
            snapshot.id,
            stage="enrichment_verification",
            payload=verification,
        )
        return verification


def provisional_verification(draft: GraphDraft) -> GraphVerification:
    """Treat every extracted edge as a potential lead for first paint."""

    return GraphVerification(
        edge_verifications=[
            EdgeVerification(
                edge_key=edge.edge_key,
                verdict="potential",
                confidence=edge.confidence,
                reason_en="Pending semantic verification.",
                evidence_refs=list(edge.evidence_refs),
            )
            for edge in draft.edges
        ]
    )


def fallback_localization(graph: AcceptedGraph) -> GraphLocalization:
    """Copy English strings while preserving all graph invariants."""

    def node_payload(node):
        return {
            "node_key": node.node_key,
            "kind": node.kind,
            "layer": node.layer,
            "label_zh": node.label_en,
            "description_zh": node.description_en,
            "company_id": node.company_id,
            "symbol": node.symbol,
            "cik": node.cik,
            "importance": node.importance,
            "confidence": node.confidence,
            "rank": node.rank,
        }

    def edge_payload(edge):
        return {
            "edge_key": edge.edge_key,
            "source_node_key": edge.source_node_key,
            "target_node_key": edge.target_node_key,
            "relationship_type": edge.relationship_type,
            "evidence_status": edge.evidence_status,
            "confidence": edge.confidence,
            "importance": edge.importance,
            "explanation_zh": edge.explanation_en,
            "evidence_refs": [item.model_dump() for item in edge.evidence_refs],
        }

    return GraphLocalization.model_validate(
        {
            "locale": "zh",
            "focus_node_key": graph.focus_node_key,
            "thesis_zh": graph.thesis_en,
            "nodes": [node_payload(node) for node in graph.accepted_nodes],
            "public_edges": [edge_payload(edge) for edge in graph.public_edges],
            "potential_edges": [
                edge_payload(edge) for edge in graph.potential_edges
            ],
            "internal_edges": [edge_payload(edge) for edge in graph.internal_edges],
        }
    )
