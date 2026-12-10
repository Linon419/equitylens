import json
from pathlib import Path

from fastapi.testclient import TestClient

from app.app import app


def test_vercel_deploys_only_the_web_service() -> None:
    root = Path(__file__).resolve().parents[2]
    config = json.loads((root / "vercel.json").read_text())

    web = config["services"]["web"]
    assert set(config["services"]) == {"web"}
    assert web["root"] == "frontend/"
    assert web["framework"] == "nextjs"
    assert config["regions"] == ["syd1"]
    assert "bindings" not in web
    assert config["rewrites"] == [
        {"source": "/(.*)", "destination": {"service": "web"}},
    ]


def test_vercel_docs_include_vps_wiring() -> None:
    root = Path(__file__).resolve().parents[2]
    guide = (root / "deploy" / "vercel" / "README.md").read_text()

    assert "INTERNAL_JOB_SECRET" not in guide
    assert "BACKEND_URL" in guide
    assert "Sydney VPS" in guide
    assert "Redis" in guide
    assert "RQ" in guide
    assert "BLOB_READ_WRITE_TOKEN" in guide
    assert "private Vercel Blob" in guide


def test_retired_vercel_workflow_surfaces_are_absent() -> None:
    root = Path(__file__).resolve().parents[2]

    assert not (root / "frontend/src/workflows").exists()
    assert not (root / "frontend/src/app/api/internal/workflows").exists()
    assert not (root / "backend/app/api/routes/internal_jobs.py").exists()
    assert not (root / "backend/vercel.json").exists()

    schema = app.openapi()
    assert not any(
        path.startswith("/api/v1/internal/jobs") for path in schema["paths"]
    )
    client = TestClient(app)
    response = client.post(
        "/api/v1/internal/jobs/11111111-1111-4111-8111-111111111111/filing-index"
    )
    assert response.status_code == 404


def test_research_bff_forces_dynamic_uncached_streaming() -> None:
    root = Path(__file__).resolve().parents[2]
    route = (
        root / "frontend/src/app/api/research/[...path]/route.ts"
    ).read_text()

    assert 'export const dynamic = "force-dynamic"' in route
    assert 'export const fetchCache = "force-no-store"' in route
    assert "streaming" in route and "upstream.body" in route
    assert '"cache-control"' in route
    assert '"x-accel-buffering"' in route
