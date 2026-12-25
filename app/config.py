"""Read the basin and operating settings once, before importing any events."""
import csv
import json
import math
from pathlib import Path
import re


STATE_KEYS = ("WU", "WL", "WD", "S", "QS", "QI", "QG")


def initial_state(row):
    values = {}
    for key in STATE_KEYS:
        unit = "m³/s" if key.startswith("Q") else "mm"
        values[key] = float(row[f"初始{key}({unit})"])
    if any(not math.isfinite(value) or value < 0 for value in values.values()):
        raise ValueError("场次索引中的蓄水和出流初值须为非负有限数")
    return values


def _station_weights(basin):
    weights = {}
    for entry in basin["泰森权重"].split(","):
        match = re.fullmatch(r"(.+?)\s*(\d+(?:\.\d+)?)", entry.strip())
        if not match or match[1] in weights:
            raise ValueError(f"雨量站权重格式错误或站名重复：{entry}")
        weights[match[1]] = float(match[2])
    if len(weights) != int(basin["雨量站数量"]) or not math.isclose(sum(weights.values()), 1):
        raise ValueError("泰森权重须与雨量站数量一致，且总和为 1")
    return weights


def load_settings(data_dir=None):
    """Return JSON-compatible settings for one immutable forecast snapshot."""
    root = Path(data_dir) if data_dir is not None else Path(__file__).resolve().parents[1] / "data"
    with (root / "basin_info.csv").open(encoding="utf-8-sig", newline="") as stream:
        basin = {row["项目"]: row["取值"].strip() for row in csv.DictReader(stream)}
    with (root / "events_index.csv").open(encoding="utf-8-sig", newline="") as stream:
        events = {row["场次编号"]: row for row in csv.DictReader(stream)}
    with (root / "scenarios.csv").open(encoding="utf-8-sig", newline="") as stream:
        bases = {row["基准场次"] for row in csv.DictReader(stream)}
    if len(bases) != 1 or not bases.issubset(events):
        raise ValueError("集合情景须指定同一个已登记的基准场次")

    runtime = json.loads((root / "runtime.json").read_text(encoding="utf-8-sig"))
    area = float(basin["流域面积 F"])
    step = int(basin["数据时段长 Δt"])
    if not math.isfinite(area) or area <= 0 or step <= 0 or not basin["出口断面"]:
        raise ValueError("流域面积、时段长度须为正，出口断面名称不能为空")
    gain = runtime["gain"]
    if type(gain) not in (float, int) or not 0 <= gain <= 1:
        raise ValueError("校正增益须介于 0 和 1 之间")
    workers = runtime["workers"]
    if type(workers) is not int or workers < 1:
        raise ValueError("集合预报并行线程数须为正整数")
    period = runtime["schedule_seconds"]
    if type(period) is not int or not 1 <= period <= 31_536_000:
        raise ValueError("默认调度周期应为一秒至一年之间的整数秒")
    default = runtime["default_event"]
    if default not in events:
        raise ValueError("默认场次须在场次索引中登记")
    return {
        "area_km2": area, "step_hours": step, "station": basin["出口断面"],
        "weights": _station_weights(basin), "gain": float(gain), "workers": workers,
        "schedule_seconds": period, "default_event": default, "ensemble_event": bases.pop(),
        "initial_state": initial_state(events[default]),
    }
