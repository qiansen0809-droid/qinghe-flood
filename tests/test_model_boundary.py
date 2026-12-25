"""Check the HTTP contract, failure atomicity and direction of application imports."""
import ast
import json
import os
from pathlib import Path
from shutil import copytree

from fastapi.testclient import TestClient
import httpx
import pytest

from app.api import create_app
from app.domain import Service


ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "data"


def test_layer_dependencies():
    layers = [
        {"api", "model_api"},
        {"scheduler", "bulletin"},
        {"domain", "engine"},
        {"storage", "model_client", "quality", "xaj_model", "legacy"},
        {"config", "model_contract"},
    ]
    ranks = {name: rank for rank, group in enumerate(layers) for name in group}
    for path in (ROOT / "app").glob("*.py"):
        if path.stem == "__init__":
            continue
        rank = ranks[path.stem]
        for node in ast.walk(ast.parse(path.read_text(encoding="utf-8-sig"))):
            modules = []
            if isinstance(node, ast.ImportFrom):
                if node.level or node.module == "app":
                    modules = [node.module] if node.module and node.module != "app" else [a.name for a in node.names]
                elif node.module and node.module.startswith("app."):
                    modules = [node.module.split(".")[1]]
            elif isinstance(node, ast.Import):
                modules = [a.name.split(".")[1] for a in node.names if a.name.startswith("app.")]
            for module in modules:
                assert ranks[module] > rank, f"{path.stem} -> {module}"
                if path.stem in {"api", "domain", "scheduler", "model_client"}:
                    assert module not in {"model_api", "engine", "xaj_model"}


def test_openapi_and_model_version(tmp_path):
    url = os.environ["QINGHE_MODEL_URL"]
    with httpx.Client(base_url=url, trust_env=False) as model:
        expected = json.loads((ROOT / "docs/model-openapi.json").read_text(encoding="utf8"))
        assert model.get("/openapi.json").json() == expected
        assert model.post("/v1/forecast", json={}).status_code == 422
        service = Service(tmp_path/"check.db", DATA)
        service.seed()
        snap = service.run("event2", ensemble=True)["snapshot"]
        assert snap["engine_hash"] == model.get("/health").json()["engine_hash"]
        with pytest.raises(ValueError, match="版本"):
            service.model.calculate({**snap, "engine_hash": "another-engine"})


@pytest.mark.parametrize("problem,code", [("offline", 503), ("timeout", 504), ("incomplete", 502)])
def test_model_failure_leaves_no_partial_run(tmp_path, monkeypatch, problem, code):
    def fail(url, **options):
        assert url.endswith("/v1/forecast")
        if problem == "offline":
            raise httpx.ConnectError("offline")
        if problem == "timeout":
            raise httpx.ReadTimeout("slow")
        return httpx.Response(200, json={"result": {}}, request=httpx.Request("POST", url))

    with TestClient(create_app(tmp_path/"failed.db", DATA, enable_scheduler=False)) as api:
        initial = api.get("/api/audit").json()
        with monkeypatch.context() as scoped:
            scoped.setattr(httpx, "post", fail)
            response = api.post("/api/runs", json={"event_id": "event2"})
            assert response.status_code == code
            assert api.get("/api/runs").json() == []
            assert api.get("/api/alerts").json() == []
            assert api.get("/api/audit").json() == initial
        assert api.post("/api/runs", json={"event_id": "event2"}).status_code == 200
        assert len(api.get("/api/alerts").json()) == 1


def test_change_config_and_replay_original(tmp_path):
    data = copytree(DATA, tmp_path/"data")
    service = Service(tmp_path/"case.db", data)
    service.seed()
    run = service.run("event4", correction=True)
    original = run["result"]
    assert original["warning"] == "正常"
    config = data/"thresholds.csv"
    config.write_text(config.read_text(encoding="utf-8-sig").replace(",500,", ",400,"), encoding="utf8")
    updated = service.run("event4", correction=True)["result"]
    assert updated["forecast"] == original["forecast"]
    assert updated["warning"] == "警戒水位"
    assert len(service.notifications()) == 1
    assert service.replay(run["id"])["match"]
