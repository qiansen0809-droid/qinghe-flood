"""Request and response types shared by the HTTP client and model server."""
from pydantic import BaseModel, ConfigDict, Field, model_validator


class WireModel(BaseModel):
    model_config = ConfigDict(allow_inf_nan=False, extra="forbid")


class InitialState(WireModel):
    WU: float = Field(ge=0)
    WL: float = Field(ge=0)
    WD: float = Field(ge=0)
    S: float = Field(ge=0)
    QS: float = Field(ge=0)
    QI: float = Field(ge=0)
    QG: float = Field(ge=0)


class Settings(WireModel):
    area_km2: float = Field(gt=0)
    step_hours: int = Field(gt=0)
    weights: dict[str, float]
    gain: float = Field(ge=0, le=1)
    workers: int = Field(gt=0)
    station: str
    ensemble_event: str
    default_event: str
    schedule_seconds: int = Field(gt=0)
    initial_state: InitialState


class Threshold(WireModel):
    level: str
    flow: float = Field(ge=0)


class Scenario(WireModel):
    id: str
    base: str
    factor: float = Field(ge=0)
    lag: int


class Series(WireModel):
    times: list[str] = Field(min_length=1)
    rain: list[float]
    em: list[float]
    observed: list[float | None]
    state: InitialState

    @model_validator(mode="after")
    def check_lengths(self):
        if any(len(column) != len(self.times) for column in (self.rain, self.em, self.observed)):
            raise ValueError("时间、面雨量、蒸发和观测序列必须等长")
        return self


class Calculation(WireModel):
    event: Series
    settings: Settings
    parameters: dict[str, float]
    correction: bool
    cutoff: str | None
    ensemble: bool
    thresholds: list[Threshold] = Field(min_length=1)
    scenarios: list[Scenario]
    expected_engine: str | None = None

    @model_validator(mode="after")
    def check_options(self):
        if self.ensemble != bool(self.scenarios) or (self.cutoff and not self.correction):
            raise ValueError("集合开关与情景列表、校正开关与截止时刻须一致")
        return self


class Score(WireModel):
    n: int
    dc: float | None
    rmse: float | None


class EnsembleMember(Scenario):
    forecast: list[float]
    peak: float


class Process(WireModel):
    times: list[str]
    observed: list[float | None]
    forecast: list[float]
    raw: list[float]
    posterior: list[float]
    metrics: Score
    warning: str
    peak: float
    peak_time: str
    members: list[EnsembleMember]
    thresholds: list[Threshold]
    p05: list[float]
    p50: list[float]
    p95: list[float]


class ModelResponse(WireModel):
    engine_hash: str
    result: Process


class ModelHealth(WireModel):
    status: str
    engine_hash: str


class Error(WireModel):
    detail: str


MODEL_ERRORS = {
    409: {"description": "模型版本与历史快照不一致", "model": Error},
    422: {"description": "输入序列、方案或设置无效", "model": Error},
}
FORECAST_ERRORS = {
    502: {"description": "模型返回的过程不完整", "model": Error},
    503: {"description": "模型服务不可用", "model": Error},
    504: {"description": "模型计算超时", "model": Error},
}
