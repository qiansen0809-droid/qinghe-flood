"""Transport and response validation for the independent forecast service."""
import math
import os

import httpx
from pydantic import ValidationError

from .model_contract import ModelResponse, Series


class ModelFailure(RuntimeError):
    def __init__(self, code, message):
        self.code = code
        super().__init__(message)


class ModelClient:
    def __init__(self, url=None):
        base = url or os.getenv("QINGHE_MODEL_URL", "http://127.0.0.1:8001")
        self.endpoint = base.rstrip("/") + "/v1/forecast"
        self.timeout = float(os.getenv("QINGHE_MODEL_TIMEOUT", "30"))
        if not math.isfinite(self.timeout) or self.timeout <= 0:
            raise ValueError("模型超时时间必须为正数")

    def calculate(self, snapshot):
        payload = {key: snapshot[key] for key in (
            "parameters", "settings", "thresholds", "correction", "cutoff", "ensemble", "scenarios"
        )}
        payload["event"] = {key: snapshot["event"][key] for key in Series.model_fields}
        payload["expected_engine"] = snapshot.get("engine_hash")
        try:
            response = httpx.post(self.endpoint, json=payload, timeout=self.timeout, trust_env=False)
        except httpx.TimeoutException as exc:
            raise ModelFailure(504, "模型计算超时，请稍后重试") from exc
        except httpx.RequestError as exc:
            raise ModelFailure(503, "模型服务连接失败，请检查模型进程") from exc
        if response.status_code in (409, 422):
            try:
                detail = response.json()["detail"]
            except (ValueError, KeyError, TypeError) as exc:
                raise ModelFailure(502, "模型错误响应无效") from exc
            raise ValueError(str(detail))
        try:
            response.raise_for_status()
            reply = ModelResponse.model_validate(response.json())
        except (httpx.HTTPStatusError, ValidationError, KeyError, TypeError, ValueError) as exc:
            raise ModelFailure(502, "模型返回无效，未保存产品") from exc
        result = reply.result
        expected = payload["event"]
        n = len(expected["times"])
        curves = [result.forecast, result.raw, result.posterior]
        curves.extend(m.forecast for m in result.members)
        bands = [result.p05, result.p50, result.p95]
        if (result.times != expected["times"] or result.observed != expected["observed"]
                or any(len(c) != n for c in curves)
                or any(len(b) != (n if payload["ensemble"] else 0) for b in bands)
                or [m.id for m in result.members] != [s["id"] for s in payload["scenarios"]]
                or result.peak != max(result.forecast)
                or result.peak_time != result.times[result.forecast.index(result.peak)]
                or not reply.engine_hash
                or (payload["expected_engine"] and reply.engine_hash != payload["expected_engine"])):
            raise ModelFailure(502, "模型结果与起报输入不一致，未保存产品")
        return reply.engine_hash, result.model_dump()
