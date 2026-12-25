"""Coordinate quality control, plan selection, model calls, signing and replay."""
import csv
import json
import math
from pathlib import Path

from .config import load_settings, initial_state
from .legacy import replay_input
from .model_client import ModelClient
from .quality import inspect_event
from .storage import SQLiteStore, digest, label


def csv_rows(path):
    with path.open(encoding="utf-8-sig",newline="") as file:
        return list(csv.DictReader(file))


class Service:
    def __init__(self, db_path, data_dir, *, model=None):
        self.path = Path(db_path)
        self.data = Path(data_dir)
        self.store = SQLiteStore(self.path)
        self.model = model or ModelClient()
        self.settings = load_settings(self.data)
        self.quality_key = digest({key: self.settings[key] for key in ("step_hours", "weights")})

    def _inspect(self, raw, state):
        event = inspect_event(raw, state, self.settings)
        event["quality_key"] = self.quality_key
        return event

    def seed(self):
        params = json.loads((self.data / "frozen_parameters.json").read_text(encoding="utf-8-sig"))
        self.store.seed_plan(params["parameters"])
        existing = {row["event_id"]: row for row in self.store.event_sources()}
        for name, row in existing.items():
            event = json.loads(row["payload"])
            if event.get("quality_key") != self.quality_key:
                doc = self._inspect(row["raw_csv"], event["state"])
                self.store.put_event(name, row["raw_csv"], doc, "system", previous=row)
        for row in csv_rows(self.data / "events_index.csv"):
            name = row["场次编号"]
            if name not in existing:
                raw = (self.data / "events" / f"{name}.csv").read_text(encoding="utf-8-sig")
                doc = self._inspect(raw, initial_state(row))
                self.store.put_event(name, raw, doc, "system", create_only=True)

    def ingest(self, event_id, csv_text, state, actor="operator"):
        doc = self._inspect(csv_text, state)
        return self.store.put_event(label(event_id), csv_text, doc, actor)

    def events(self):
        return self.store.events()

    def event_detail(self, event_id):
        return self.store.event_detail(event_id)

    def plans(self):
        return self.store.plans()

    def save_plan(self, name, parameters, actor="operator"):
        limits = csv_rows(self.data / "params_initial.csv")
        if not isinstance(parameters, dict) or set(parameters) != {r["参数"] for r in limits}:
            raise ValueError("方案参数须与参数表一致")
        p = {k: float(v) for k, v in parameters.items()}
        for row in limits:
            lo, hi = map(float, row["参考范围"].split("~"))
            if not lo <= p[row["参数"]] <= hi:
                raise ValueError(f'{row["参数"]} 须在 [{lo}, {hi}] 内')
        step = self.settings["step_hours"]
        if not 2*p["KE"]*p["X"] <= step <= 2*p["KE"]*(1-p["X"]):
            raise ValueError(f"KE 与 X 不满足 {step} 小时河道稳定条件")
        return self.store.save_plan(label(name), p, actor)

    def activate(self, plan_id, actor="operator"):
        return self.store.activate(plan_id, actor)

    def delete_plan(self, plan_id, actor="operator"):
        return self.store.delete_plan(plan_id, actor)

    def _rules(self):
        levels=[dict(level=r["项目"],flow=float(r["相应流量(m³/s)"])) for r in csv_rows(self.data/"thresholds.csv")]
        scenarios=[dict(id=r["情景编号"],base=r["基准场次"],factor=float(r["降雨缩放系数"]),lag=int(r["雨型时移(时段)"]))
                   for r in csv_rows(self.data/"scenarios.csv")]
        if not levels or any(not math.isfinite(r["flow"]) or r["flow"] < 0 for r in levels):
            raise ValueError("请检查流量阈值配置")
        if not scenarios or any(not math.isfinite(r["factor"]) or r["factor"] < 0 for r in scenarios):
            raise ValueError("请检查集合情景配置")
        return levels, scenarios

    def run(self, event_id, plan_id=None, correction=False, ensemble=False, actor="operator", cutoff=None):
        event, source_hash, plan = self.store.inputs(event_id, plan_id)
        if event["quality"] == "blocked":
            raise ValueError("场次存在阻断型质控问题，请修正后重新入库")
        if event.get("quality_key") != self.quality_key:
            raise ValueError("流域配置已变更，请重新导入场次")
        levels, scenarios = self._rules()
        if ensemble and any(s["base"] != event_id for s in scenarios):
            raise ValueError(f'集合情景适用于 {self.settings["ensemble_event"]}')
        if cutoff and not correction:
            raise ValueError("校正截止时间只适用于已启用状态校正的预报")
        snapshot = dict(event=event, event_id=event_id, source_sha256=source_hash,
                        parameters=plan["parameters"], plan_id=plan["id"], plan_name=plan["name"],
                        plan_version=plan["version"], settings=self.settings, correction=bool(correction),
                        ensemble=bool(ensemble), cutoff=cutoff, thresholds=levels,
                        scenarios=scenarios if ensemble else [])
        engine_hash, result = self.model.calculate(snapshot)
        snapshot["engine_hash"] = engine_hash
        return self.store.save_run(snapshot, result, actor)

    def runs(self):
        return self.store.runs()

    def detail(self, run_id):
        return self.store.detail(run_id)

    def issue(self, run_id, actor="operator"):
        return self.store.issue(run_id, actor)

    def replay(self, run_id, actor="operator"):
        old = self.detail(run_id)
        snap = old["snapshot"]
        if digest(snap) != old["snapshot_hash"] or digest(old["result"]) != old["result_hash"]:
            raise ValueError("历史快照或结果摘要不一致")
        _, result = self.model.calculate(replay_input(snap))
        actual = digest(result)
        self.store.record_replay(actor, run_id)
        return {"run_id": run_id, "match": actual == old["result_hash"],
                "result_hash": actual, "snapshot_hash": old["snapshot_hash"]}

    def notifications(self):
        return self.store.notifications()

    def read_notification(self, notification_id, actor="operator"):
        return self.store.read_notification(notification_id, actor)

    def audit(self):
        return self.store.audit()
