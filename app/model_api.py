"""Stateless hydrology service. Inputs arrive in the request, never from SQLite."""
import hashlib
from pathlib import Path

from fastapi import FastAPI, HTTPException, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse

from .engine import forecast
from .model_contract import Calculation, ModelResponse, ModelHealth, MODEL_ERRORS
from .xaj_model import PARAM_NAMES


def engine_version():
    sources = [Path(__file__).with_name(name).read_text(encoding="utf-8-sig").encode()
               for name in ("engine.py", "xaj_model.py")]
    return hashlib.sha256(b"\0".join(sources)).hexdigest()


ENGINE_HASH = engine_version()
app = FastAPI(title="青河水文模型服务", version="1.0.0")


@app.exception_handler(RequestValidationError)
async def validation_error(request: Request, exc: RequestValidationError):
    return JSONResponse(status_code=422, content={"detail": str(exc.errors()[0]["msg"])})


@app.get("/health", response_model=ModelHealth, summary="模型版本及运行状态")
def health():
    return {"status": "ok", "engine_hash": ENGINE_HASH}


@app.post("/v1/forecast", response_model=ModelResponse, responses=MODEL_ERRORS, summary="按一次起报的输入计算出口过程")
def calculate(body: Calculation):
    if body.expected_engine is not None and body.expected_engine != ENGINE_HASH:
        raise HTTPException(409, "模型代码版本已变化，请使用原版本回放")
    if set(body.parameters) != set(PARAM_NAMES):
        raise HTTPException(422, "模型需要完整的新安江参数")
    try:
        result = forecast(body.model_dump())
    except (ValueError, ArithmeticError) as exc:
        raise HTTPException(422, str(exc)) from exc
    return {"engine_hash": ENGINE_HASH, "result": result}
