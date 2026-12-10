// AUTO-GENERATED from FastAPI OpenAPI schema by scripts/export_protocol.py.
// Do not edit by hand. Re-generate via: uv run --project backend python scripts/export_protocol.py --write

export const EQUITYLENS_API_VERSION = "2026-07-15" as const;
export const EQUITYLENS_API_VERSION_HEADER = "EquityLens-Version" as const;
export const EQUITYLENS_SUPPORTED_API_VERSIONS = ["2026-07-13", "2026-07-15"] as const;
export const EQUITYLENS_OPENAPI_SHA256 = "fcd6d0aa8785289095208276b9a8cf509e0ce407eb0577b40af656bcf7f00f61" as const;

export type EquityLensApiVersion = (typeof EQUITYLENS_SUPPORTED_API_VERSIONS)[number];

export interface ApiSchemas {
  "AuthResponse": {
    "access_expires_in": number;
    "access_token": string;
    "refresh_expires_in": number;
    "refresh_token": string;
    "token_type"?: string;
    "user": ApiSchemas["UserPublic"];
  };
  "BusinessClaimContext": {
    "id": string;
    "kind"?: "business_claim";
    "snapshot_id": string;
  };
  "ChatQuotaStatus": {
    "limit": number;
    "remaining": number;
    "resets_at": string;
    "used": number;
  };
  "ChatReadiness": {
    "company_symbol": string;
    "filing_index": ApiSchemas["ReadinessResource"];
    "filing_text": ApiSchemas["ReadinessResource"];
    "intelligence": ApiSchemas["ReadinessResource"];
    "supply_chain_graph": ApiSchemas["ReadinessResource"];
    "web_recency": ApiSchemas["ReadinessResource"];
  };
  "CitationDraft": {
    "citation_id": string;
    "excerpt": string;
    "section_id": string;
  };
  "CitationPublic": {
    "excerpt": string;
    "id": string;
    "ordinal": number;
    "published_at": string | null;
    "retrieved_at": string;
    "source_anchor": string | null;
    "source_id": string | null;
    "source_kind": "filing" | "financial" | "intelligence" | "graph" | "web";
    "source_tier": "primary" | "trusted_secondary" | "derived";
    "source_url": string;
    "title": string;
    "verification": "verified" | "supporting";
  };
  "CompanyPublic": {
    "cik": string;
    "description": string | null;
    "exchange": string | null;
    "industry": string | null;
    "name": string;
    "sector": string | null;
    "symbol": string;
  };
  "CompanySearchItem": {
    "exchange": string | null;
    "name": string;
    "symbol": string;
  };
  "CompanySearchResponse": {
    "count": number;
    "items": ApiSchemas["CompanySearchItem"][];
  };
  "ConversationCreate": {
    "locale": "en-US" | "zh-CN";
    "title"?: string | null;
  };
  "ConversationPatch": {
    "title": string;
  };
  "ConversationPublic": {
    "archived_at": string | null;
    "company_id": number;
    "created_at": string;
    "expires_at": string | null;
    "id": string;
    "locale": "en-US" | "zh-CN";
    "title": string;
    "updated_at": string;
  };
  "FilingIndexSyncResponse": {
    "filing_id"?: string | null;
    "job"?: ApiSchemas["JobPublic"] | null;
    "status": "accepted" | "active_job" | "ready";
  };
  "FinancialMetricContext": {
    "kind"?: "financial_metric";
    "metric_key": string;
    "period_key": string;
  };
  "FinancialPoint": {
    "accession_number": string;
    "end_date": string;
    "period_key": string;
    "source_url": string;
    "unit": string;
    "value": string;
  };
  "FinancialSeries": {
    "annual": ApiSchemas["FinancialPoint"][];
    "metric_key": string;
    "missing_reason"?: string | null;
    "ttm": ApiSchemas["FinancialPoint"] | null;
  };
  "FinancialsResponse": {
    "fetched_at": string;
    "freshness": "fresh" | "stale";
    "series": ApiSchemas["FinancialSeries"][];
    "source"?: "SEC XBRL Company Facts";
    "symbol": string;
  };
  "GoogleAuthRequest": {
    "credential": string;
    "preferred_locale": "en-US" | "zh-CN";
  };
  "GraphRefreshRequest": {
    "force_refresh"?: boolean;
  };
  "GraphRefreshResponse": {
    "job"?: ApiSchemas["JobPublic"] | null;
    "job_id"?: string | null;
    "quota": ApiSchemas["QuotaStatus"];
    "snapshot_id"?: string | null;
    "status": "accepted" | "active_job" | "reused_snapshot";
  };
  "HTTPValidationError": {
    "detail"?: ApiSchemas["ValidationError"][];
  };
  "IntelligenceClaim": {
    "citation_ids": string[];
    "claim_id": string;
    "confidence": "High" | "Medium" | "Low";
    "explanation": string;
    "revenue_period"?: string | null;
    "revenue_share"?: string | null;
    "title": string;
  };
  "IntelligenceResponse": {
    "citations": ApiSchemas["PublicCitation"][];
    "content": ApiSchemas["LocalizedIntelligence"];
    "evidence_coverage": "complete" | "partial" | "insufficient_evidence";
    "filing_date": string;
    "filing_type": "10-K" | "20-F";
    "filing_url": string;
    "generated_at": string;
    "model_id": string;
    "overall_confidence": "High" | "Medium" | "Low" | null;
    "snapshot_id": string;
    "symbol": string;
  };
  "JobPublic": {
    "attempt_count": number;
    "company_symbol": string;
    "created_at": string;
    "current_step": string;
    "error_code": string | null;
    "graph_snapshot_id": string | null;
    "id": string;
    "provider_run_id": string | null;
    "result_kind": "company_intelligence" | "supply_chain_graph" | "filing_index";
    "retry_eligible": boolean;
    "snapshot_id": string | null;
    "state": string;
    "updated_at": string;
  };
  "LivenessResponse": {
    "status"?: "ok";
  };
  "LocalizedIntelligence": {
    "citations": ApiSchemas["CitationDraft"][];
    "company_layer": ApiSchemas["IntelligenceClaim"][];
    "competitors": ApiSchemas["IntelligenceClaim"][];
    "core_businesses": ApiSchemas["IntelligenceClaim"][];
    "downstream": ApiSchemas["IntelligenceClaim"][];
    "evidence_coverage": "complete" | "partial" | "insufficient_evidence";
    "locale": "en" | "zh";
    "material_dependencies": ApiSchemas["IntelligenceClaim"][];
    "overall_confidence": "High" | "Medium" | "Low" | null;
    "revenue_engines": ApiSchemas["IntelligenceClaim"][];
    "upstream": ApiSchemas["IntelligenceClaim"][];
  };
  "LogoutRequest": {
    "refresh_token": string;
  };
  "MarketMetric": {
    "missing_reason"?: string | null;
    "value": string | null;
  };
  "MarketMetricContext": {
    "kind"?: "market_metric";
    "metric_key": "price" | "market_cap" | "trailing_eps" | "trailing_pe" | "forward_pe";
    "observed_at"?: string | null;
  };
  "MarketResponse": {
    "currency": string;
    "fetched_at": string;
    "forward_pe": ApiSchemas["MarketMetric"];
    "freshness": "fresh" | "stale";
    "market_cap": ApiSchemas["MarketMetric"];
    "observed_at": string;
    "previous_close": ApiSchemas["MarketMetric"];
    "price": ApiSchemas["MarketMetric"];
    "price_change": ApiSchemas["MarketMetric"];
    "price_change_percent": ApiSchemas["MarketMetric"];
    "provider": string;
    "symbol": string;
    "trailing_eps": ApiSchemas["MarketMetric"];
    "trailing_pe": ApiSchemas["MarketMetric"];
  };
  "MessageCreate": {
    "client_request_id": string;
    "content": string;
    "context"?: Array<(ApiSchemas["MarketMetricContext"] | ApiSchemas["FinancialMetricContext"] | ApiSchemas["BusinessClaimContext"] | ApiSchemas["SupplyChainNodeContext"] | ApiSchemas["SupplyChainEdgeContext"])>;
    "locale": "en-US" | "zh-CN";
  };
  "MessagePage": {
    "items": ApiSchemas["MessagePublic"][];
    "next_cursor": string | null;
  };
  "MessagePublic": {
    "attempt_count": number;
    "citations"?: ApiSchemas["CitationPublic"][];
    "completed_at": string | null;
    "content": string;
    "conversation_id": string;
    "created_at": string;
    "error_code": string | null;
    "evidence_coverage": "complete" | "partial" | "insufficient" | null;
    "id": string;
    "locale": "en-US" | "zh-CN";
    "reply_to_message_id": string | null;
    "response_kind"?: "conversation" | "clarification" | "research" | null;
    "role": "user" | "assistant";
    "state": "pending" | "planning" | "completed" | "failed";
  };
  "PreferencesUpdate": {
    "preferred_locale": "en-US" | "zh-CN";
  };
  "PublicCitation": {
    "excerpt": string;
    "filing_date": string;
    "filing_type": "10-K" | "20-F";
    "id": string;
    "section": string;
    "source_anchor": string;
    "source_url": string;
  };
  "PublicGraphCitation": {
    "confidence": number;
    "excerpt": string;
    "id": string;
    "locator": string;
    "source_id": string;
    "source_key": string;
    "support_role": "primary" | "corroborating";
  };
  "PublicGraphEdge": {
    "citations": ApiSchemas["PublicGraphCitation"][];
    "confidence": "High" | "Medium" | "Low";
    "edge_key": string;
    "evidence_status": "verified" | "potential";
    "explanation": string;
    "id": string;
    "importance": number;
    "relationship_type": "supplies" | "manufactures_for" | "distributes_for" | "sells_to" | "licenses_to" | "platform_for" | "component_of" | "serves_market";
    "source": string;
    "target": string;
  };
  "PublicGraphNode": {
    "cik"?: string | null;
    "confidence": "High" | "Medium" | "Low";
    "description": string;
    "id": string;
    "importance": number;
    "kind": "company" | "business" | "product" | "category";
    "label": string;
    "layer": "upstream" | "core" | "downstream";
    "node_key": string;
    "rank": number;
    "symbol"?: string | null;
  };
  "PublicGraphSnapshotSummary": {
    "edge_count": number;
    "enrichment_status": "pending" | "complete";
    "evidence_coverage": "complete" | "partial" | "insufficient_evidence";
    "focus_node_key": string;
    "generated_at": string;
    "id": string;
    "model_id": string;
    "node_count": number;
    "overall_confidence": "High" | "Medium" | "Low" | null;
    "status": "completed" | "insufficient_evidence";
    "symbol": string;
    "thesis": string;
  };
  "PublicGraphSource": {
    "canonical_url": string;
    "id": string;
    "published_at"?: string | null;
    "publisher": string;
    "source_id": string;
    "source_key": string;
    "source_type": "sec_filing" | "annual_report" | "ir_page" | "official_press_release";
    "title": string;
  };
  "PublicSupplyChainGraph": {
    "edges": ApiSchemas["PublicGraphEdge"][];
    "nodes": ApiSchemas["PublicGraphNode"][];
    "quota": ApiSchemas["QuotaStatus"];
    "refresh_job"?: ApiSchemas["JobPublic"] | null;
    "snapshot": ApiSchemas["PublicGraphSnapshotSummary"];
    "sources": ApiSchemas["PublicGraphSource"][];
  };
  "QuotaStatus": {
    "limit": number;
    "remaining": number;
    "resets_at": string;
    "used": number;
  };
  "ReadinessResource": {
    "action": "company_analysis" | "filing_index" | "supply_chain_graph" | null;
    "state": "ready" | "missing" | "running" | "failed" | "on_demand";
  };
  "ReadinessResponse": {
    "api_version"?: string;
    "deployment_target": string;
    "status"?: "ready";
  };
  "RefreshRequest": {
    "refresh_token": string;
  };
  "RetryCreate": {
    "client_request_id": string;
  };
  "ReverseVerificationResponse": {
    "disclosed_percent"?: string | null;
    "edge_id": string;
    "evidence_status": "verified" | "potential";
    "excerpt"?: string | null;
    "seller_symbol"?: string | null;
    "source_url"?: string | null;
    "status": "upgraded" | "corroborated" | "no_disclosure" | "not_public" | "unsupported_edge" | "filing_unavailable";
  };
  "SupplyChainEdgeContext": {
    "id": string;
    "kind"?: "supply_chain_edge";
    "snapshot_id": string;
  };
  "SupplyChainNodeContext": {
    "id": string;
    "kind"?: "supply_chain_node";
    "snapshot_id": string;
  };
  "SyncResponse": {
    "job"?: ApiSchemas["JobPublic"] | null;
    "quota": ApiSchemas["QuotaStatus"];
    "snapshot_id"?: string | null;
    "status": "accepted" | "active_job" | "reused_snapshot";
  };
  "TokenResponse": {
    "access_expires_in": number;
    "access_token": string;
    "refresh_expires_in": number;
    "refresh_token": string;
    "token_type"?: string;
  };
  "UserPublic": {
    "avatar_url": string | null;
    "created_at": string;
    "email": string;
    "full_name": string | null;
    "id": number;
    "preferred_locale": "en-US" | "zh-CN";
  };
  "ValidationError": {
    "ctx"?: Record<string, unknown>;
    "input"?: unknown;
    "loc": Array<(string | number)>;
    "msg": string;
    "type": string;
  };
  "WatchlistItem": {
    "added_at": string;
    "exchange": string | null;
    "name": string;
    "price": string | null;
    "symbol": string;
    "trailing_pe": string | null;
  };
  "WatchlistMutation": {
    "in_watchlist": boolean;
    "symbol": string;
  };
  "WatchlistResponse": {
    "count": number;
    "items": ApiSchemas["WatchlistItem"][];
  };
}

export const API_ENDPOINTS = {
  "/": ["GET"],
  "/api/v1/agent-quota": ["GET"],
  "/api/v1/auth/google": ["POST"],
  "/api/v1/auth/logout": ["POST"],
  "/api/v1/auth/me": ["GET"],
  "/api/v1/auth/me/preferences": ["PATCH"],
  "/api/v1/auth/refresh": ["POST"],
  "/api/v1/chat-quota": ["GET"],
  "/api/v1/companies/search": ["GET"],
  "/api/v1/companies/{symbol}": ["GET"],
  "/api/v1/companies/{symbol}/chat-index/sync": ["POST"],
  "/api/v1/companies/{symbol}/chat-readiness": ["GET"],
  "/api/v1/companies/{symbol}/conversations": ["GET", "POST"],
  "/api/v1/companies/{symbol}/financials": ["GET"],
  "/api/v1/companies/{symbol}/intelligence": ["GET"],
  "/api/v1/companies/{symbol}/market": ["GET"],
  "/api/v1/companies/{symbol}/supply-chain-graph": ["GET"],
  "/api/v1/companies/{symbol}/supply-chain-graph/edges/{edge_id}/reverse-verify": ["POST"],
  "/api/v1/companies/{symbol}/supply-chain-graph/sync": ["POST"],
  "/api/v1/companies/{symbol}/sync": ["POST"],
  "/api/v1/conversations/{conversation_id}": ["DELETE", "GET", "PATCH"],
  "/api/v1/conversations/{conversation_id}/messages": ["GET", "POST"],
  "/api/v1/conversations/{conversation_id}/messages/{assistant_message_id}/retry": ["POST"],
  "/api/v1/health": ["GET"],
  "/api/v1/health/live": ["GET"],
  "/api/v1/health/ready": ["GET"],
  "/api/v1/jobs/{job_id}": ["GET"],
  "/api/v1/jobs/{job_id}/retry": ["POST"],
  "/api/v1/watchlist": ["GET"],
  "/api/v1/watchlist/{symbol}": ["DELETE", "POST"],
} as const;

export type ApiEndpointPath = keyof typeof API_ENDPOINTS;
