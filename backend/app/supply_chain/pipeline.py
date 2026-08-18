import asyncio
from uuid import UUID

from loguru import logger
from pydantic import BaseModel

from app.core.errors import DomainError
from app.models.job_model import IngestionJob
from app.models.supply_chain_model import SupplyChainGraphSnapshot
from app.supply_chain._pipeline_lifecycle import GraphPipelineLifecycle
from app.supply_chain._pipeline_stages import (
    SupplyChainStageRunner,
    provisional_verification,
)
from app.supply_chain._pipeline_support import (
    PUBLIC_GRAPH_STATUSES,
    company_identity,
    source_fingerprint,
)
from app.supply_chain.collector import SourceCollectionError
from app.supply_chain.pipeline_types import SupplyChainPipelineServices
from app.supply_chain.repository import PublishGraphCommand, PublishPreviewCommand
from app.supply_chain.schemas import (
    AcceptedGraph,
    CompanyIdentity,
    GraphDraft,
    GraphLocalization,
    OfficialSourceDocument,
    SourcePlan,
)
from app.supply_chain.source_planner import select_deterministic_sources

__all__ = [
    "SupplyChainGraphPipeline",
    "SupplyChainPipelineServices",
    "source_fingerprint",
]
_STEP_ARTIFACTS = {
    "collect": "source_plan",
    "extract": "draft",
    "resolve": "resolved",
    "verify": "accepted",
    "localize": "localization",
}


class SupplyChainGraphPipeline:
    def __init__(self, services: SupplyChainPipelineServices) -> None:
        self.services = services
        self._lifecycle = GraphPipelineLifecycle(services)
        self._stages = SupplyChainStageRunner(services)
        self._source_cache: dict[
            UUID,
            tuple[CompanyIdentity, list[OfficialSourceDocument]],
        ] = {}

    async def run(self, job_id: UUID) -> SupplyChainGraphSnapshot:
        collected = await self.collect(job_id)
        if self._is_enriched(collected):
            return collected
        if self._is_pending(collected):
            return await self.enrich(job_id)
        await self.extract(job_id)
        await self.resolve(job_id)
        preview = await self.preview(job_id)
        return await self.enrich(job_id) if self._enrichment_ready(preview) else preview

    def is_step_complete(self, job_id: UUID, step: str) -> bool:
        job = self._job(job_id)
        snapshot = self._lifecycle.snapshot(job.graph_snapshot_id)
        if step == "preview":
            return snapshot is not None and self._is_pending(snapshot)
        if step == "enrich":
            return snapshot is not None and self._is_enriched(snapshot)
        if self._is_enriched(snapshot):
            return True
        if step == "publish":
            return False
        artifact = _STEP_ARTIFACTS.get(step)
        if artifact is None:
            raise DomainError("GRAPH_STEP_INVALID", 422)
        return snapshot is not None and self._stage(snapshot, artifact) is not None

    def resume_retry(self, job_id: UUID) -> None:
        job = self._job(job_id)
        if job.state == "failed":
            self._lifecycle.resume_retry(job_id)

    async def collect(self, job_id: UUID) -> SupplyChainGraphSnapshot:
        job = self._job(job_id)
        completed = self._lifecycle.completed_snapshot(job)
        if completed is not None and self._is_enriched(completed):
            return completed
        linked = self._lifecycle.snapshot(job.graph_snapshot_id)
        if linked is not None and self._is_enriched(linked):
            return linked
        if linked is not None and self._is_pending(linked):
            if job.state == "failed":
                self._lifecycle.resume_retry(job.id)
                job = self._job(job_id)
            return (
                linked
                if job.state == "completed"
                else self._lifecycle.complete(job, linked)
            )
        if linked is not None and self._stage(linked, "source_plan") is not None:
            self._lifecycle.revive_snapshot(linked)
            return linked
        try:
            company = self._lifecycle.company(job)
            identity = company_identity(company)
            self._lifecycle.advance_to(job, "collecting")
            tools = await self.services.collector.prepare_catalog(company=identity)
            selection = await select_deterministic_sources(
                company=identity,
                tools=tools,
            )
            plan = selection.plan
            sources = selection.documents
            self._require_sources(sources)
            snapshot = self._lifecycle.snapshot_for_sources(company, sources)
            self._lifecycle.link_snapshot(job, snapshot)
            if snapshot.status in PUBLIC_GRAPH_STATUSES:
                return self._lifecycle.complete(job, snapshot)
            self._lifecycle.revive_snapshot(snapshot)
            self.services.repository.save_stage(
                snapshot.id,
                stage="source_plan",
                payload=plan,
            )
            self._source_cache[snapshot.id] = (identity, sources)
            return snapshot
        except Exception as error:
            self._lifecycle.fail(job_id, "collecting", error)
            raise

    async def extract(
        self,
        job_id: UUID,
    ) -> GraphDraft | SupplyChainGraphSnapshot:
        job, snapshot, completed = self._stage_context(job_id)
        if completed is not None:
            return completed
        stored = self._stage(snapshot, "draft")
        if stored is not None:
            return GraphDraft.model_validate(stored)
        try:
            identity, sources = await self._sources(job, snapshot)
            self._lifecycle.advance_to(job, "extracting")
            return await self._stages.draft(snapshot, identity, sources)
        except Exception as error:
            self._lifecycle.fail(job_id, "extracting", error)
            raise

    async def resolve(
        self,
        job_id: UUID,
    ) -> GraphDraft | SupplyChainGraphSnapshot:
        job, snapshot, completed = self._stage_context(job_id)
        if completed is not None:
            return completed
        stored = self._stage(snapshot, "resolved")
        if stored is not None:
            return GraphDraft.model_validate(stored)
        try:
            draft = self._required_stage(snapshot, "draft", GraphDraft)
            self._lifecycle.advance_to(job, "resolving")
            return await self._stages.resolved_draft(snapshot, draft)
        except Exception as error:
            self._lifecycle.fail(job_id, "resolving", error)
            raise

    async def verify(
        self,
        job_id: UUID,
    ) -> AcceptedGraph | SupplyChainGraphSnapshot:
        job, snapshot, completed = self._stage_context(job_id)
        if completed is not None:
            return completed
        stored = self._stage(snapshot, "accepted")
        if stored is not None:
            return AcceptedGraph.model_validate(stored)
        try:
            resolved = self._required_stage(snapshot, "resolved", GraphDraft)
            _, sources = await self._sources(job, snapshot)
            self._lifecycle.advance_to(job, "verifying")
            verification = await self._stages.verification(
                snapshot,
                resolved,
                sources,
            )
            return self._stages.accepted_graph(
                snapshot,
                resolved,
                verification,
                sources,
            )
        except Exception as error:
            self._lifecycle.fail(job_id, "verifying", error)
            raise

    async def preview(self, job_id: UUID) -> SupplyChainGraphSnapshot:
        job, snapshot, completed = self._stage_context(job_id)
        if completed is not None:
            return completed
        if self._is_pending(snapshot):
            return snapshot
        try:
            resolved = self._required_stage(snapshot, "resolved", GraphDraft)
            _, sources = await self._sources(job, snapshot)
            self._lifecycle.advance_to(job, "verifying")
            provisional = provisional_verification(resolved)
            self.services.repository.save_stage(
                snapshot.id,
                stage="preview_verification",
                payload=provisional,
            )
            accepted = self._stages.accepted_graph(
                snapshot,
                resolved,
                provisional,
                sources,
                stage="preview_accepted",
            )
            preview = accepted.model_copy(
                update={
                    "status": "insufficient_evidence",
                    "public_edges": [],
                    "potential_edges": [
                        edge.model_copy(update={"evidence_status": "potential"})
                        for edge in [*accepted.public_edges, *accepted.potential_edges]
                    ],
                    "reason_codes": [
                        *dict.fromkeys(
                            [*accepted.reason_codes, "BACKGROUND_VERIFICATION_PENDING"]
                        )
                    ],
                }
            )
            self.services.repository.save_stage(
                snapshot.id,
                stage="preview",
                payload=preview,
            )
            localization = await self._stages.localization(
                snapshot,
                preview,
                stage="preview_localization",
                allow_fallback=True,
            )
            published = self.services.repository.publish_preview(
                PublishPreviewCommand(
                    snapshot_id=snapshot.id,
                    graph=preview,
                    localization=localization,
                    now=self._lifecycle.now(),
                )
            )
            return self._lifecycle.complete(job, published)
        except Exception as error:
            self._lifecycle.fail(job_id, "verifying", error)
            raise

    async def enrich(self, job_id: UUID) -> SupplyChainGraphSnapshot:
        job = self._job(job_id)
        snapshot = self._lifecycle.snapshot(job.graph_snapshot_id)
        if snapshot is None:
            raise DomainError("GRAPH_SNAPSHOT_NOT_FOUND", 404)
        if self._is_enriched(snapshot):
            return snapshot
        if not self._is_pending(snapshot):
            raise DomainError("GRAPH_ENRICHMENT_NOT_PENDING", 409)
        try:
            resolved = self._required_stage(snapshot, "resolved", GraphDraft)
            _, sources = await self._sources(job, snapshot)
            verification = await self._stages.enrichment_verification(
                snapshot,
                resolved,
                sources,
            )
            graph = self._stages.accepted_graph(
                snapshot,
                resolved,
                verification,
                sources,
                stage="enriched_accepted",
            )
            localization = await self._stages.localization(
                snapshot,
                graph,
                stage="enriched_localization",
            )
            return self.services.repository.replace_pending(
                PublishGraphCommand(
                    snapshot_id=snapshot.id,
                    graph=graph,
                    localization=localization,
                    now=self._lifecycle.now(),
                )
            )
        except Exception as error:
            logger.warning(
                "Graph enrichment finalized with preview: job_id={} error={}",
                job_id,
                type(error).__name__,
            )
            return self.services.repository.finalize_pending_preview(
                snapshot.id,
                now=self._lifecycle.now(),
                reason_code="BACKGROUND_VERIFICATION_FAILED",
            )

    async def localize(
        self,
        job_id: UUID,
    ) -> GraphLocalization | SupplyChainGraphSnapshot:
        job, snapshot, completed = self._stage_context(job_id)
        if completed is not None:
            return completed
        try:
            graph = self._required_stage(snapshot, "accepted", AcceptedGraph)
            self._lifecycle.advance_to(job, "localizing")
            return await self._stages.localization(snapshot, graph)
        except Exception as error:
            self._lifecycle.fail(job_id, "localizing", error)
            raise

    async def publish(self, job_id: UUID) -> SupplyChainGraphSnapshot:
        job, snapshot, completed = self._stage_context(job_id)
        if completed is not None:
            return completed
        try:
            graph = self._required_stage(snapshot, "accepted", AcceptedGraph)
            localization = self._required_stage(
                snapshot,
                "localization",
                GraphLocalization,
            )
            published = self.services.repository.publish(
                PublishGraphCommand(
                    snapshot_id=snapshot.id,
                    graph=graph,
                    localization=localization,
                    now=self._lifecycle.now(),
                )
            )
            return self._lifecycle.complete(job, published)
        except Exception as error:
            self._lifecycle.fail(job_id, "localizing", error)
            raise

    async def _sources(
        self,
        job: IngestionJob,
        snapshot: SupplyChainGraphSnapshot,
    ) -> tuple[CompanyIdentity, list[OfficialSourceDocument]]:
        cached = self._source_cache.get(snapshot.id)
        if cached is not None:
            return cached
        plan = self._required_stage(snapshot, "source_plan", SourcePlan)
        identity = company_identity(self._lifecycle.company(job))
        tools = await self.services.collector.prepare_catalog(company=identity)
        results = await asyncio.gather(
            *(
                tools.fetch_official_source(source_id=source_id)
                for source_id in plan.selected_source_ids
            )
        )
        sources = list(results)
        self._require_sources(sources)
        if source_fingerprint(sources) != snapshot.source_fingerprint:
            raise SourceCollectionError("SOURCE_VERSION_CHANGED", retryable=True)
        self._source_cache[snapshot.id] = (identity, sources)
        return identity, sources

    def _stage_context(
        self,
        job_id: UUID,
    ) -> tuple[
        IngestionJob,
        SupplyChainGraphSnapshot,
        SupplyChainGraphSnapshot | None,
    ]:
        job = self._job(job_id)
        snapshot = self._lifecycle.snapshot(job.graph_snapshot_id)
        if snapshot is None:
            raise DomainError("GRAPH_SNAPSHOT_NOT_FOUND", 404)
        if self._is_enriched(snapshot):
            completed = self._lifecycle.completed_snapshot(job)
            assert completed is not None
            return job, completed, completed
        self._lifecycle.revive_snapshot(snapshot)
        return job, snapshot, None

    def _job(self, job_id: UUID) -> IngestionJob:
        job = self._lifecycle.lock_job(job_id)
        self._lifecycle.require_graph_job(job)
        return job

    def _terminal(self, job_id: UUID) -> SupplyChainGraphSnapshot | None:
        job = self._job(job_id)
        snapshot = self._lifecycle.snapshot(job.graph_snapshot_id)
        return snapshot if self._is_enriched(snapshot) else None

    @staticmethod
    def _is_pending(snapshot: SupplyChainGraphSnapshot | None) -> bool:
        return bool(
            snapshot is not None
            and snapshot.status == "insufficient_evidence"
            and snapshot.content_en.get("enrichment_status") == "pending"
            and snapshot.content_zh.get("enrichment_status") == "pending"
        )

    @staticmethod
    def _is_enriched(snapshot: SupplyChainGraphSnapshot | None) -> bool:
        return bool(
            snapshot is not None
            and snapshot.status in PUBLIC_GRAPH_STATUSES
            and snapshot.content_en.get("enrichment_status") == "complete"
            and snapshot.content_zh.get("enrichment_status") == "complete"
        )

    @classmethod
    def _enrichment_ready(cls, snapshot: SupplyChainGraphSnapshot) -> bool:
        return cls._is_pending(snapshot)

    def _stage(
        self,
        snapshot: SupplyChainGraphSnapshot,
        name: str,
    ) -> dict | None:
        return self.services.repository.load_stage(snapshot.id, stage=name)

    def _required_stage[ModelT: BaseModel](
        self,
        snapshot: SupplyChainGraphSnapshot,
        name: str,
        model: type[ModelT],
    ) -> ModelT:
        payload = self._stage(snapshot, name)
        if payload is None:
            raise DomainError("GRAPH_STAGE_PREREQUISITE_MISSING", 409)
        return model.model_validate(payload)

    @staticmethod
    def _require_sources(sources: list[OfficialSourceDocument]) -> None:
        if not sources:
            raise SourceCollectionError("SOURCE_SELECTION_EMPTY")
