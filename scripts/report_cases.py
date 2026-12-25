"""Reproduce the independent flood, threshold, and version comparisons in the report."""
import csv
import json
import tempfile
from pathlib import Path

import numpy as np

from app.domain import Service
from app.engine import shifted
from app.xaj_model import simulate


ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT / "docs" / "evidence"


def write_rows(name, rows):
    with (OUTPUT / name).open("w", newline="", encoding="utf-8") as stream:
        writer = csv.DictWriter(stream, fieldnames=rows[0].keys())
        writer.writeheader()
        writer.writerows(rows)


def independent_event(service):
    run = service.run("event4", correction=True)
    data = run["snapshot"]["event"]
    times = data["times"]
    parameters = run["snapshot"]["parameters"]
    model = simulate(data["rain"], data["em"], parameters, data["state"], settings=service.settings)
    result = run["result"]
    observed = np.array(data["observed"])
    peak = int(np.argmax(observed))
    rain_start = next(i for i, rain in enumerate(data["rain"]) if rain > 0)
    # Use the observed peak to define the same windows for both hydrographs.
    windows = {"before_rain": (0, rain_start), "rise_to_peak": (rain_start, peak + 1),
               "next_24h": (peak + 1, peak + 5), "late_recession": (peak + 5, len(times))}
    records = []
    for i, stamp in enumerate(times):
        records.append({"time": stamp, "rain_mm": data["rain"][i], "evap_pan_mm": data["em"][i],
                        "soil_storage_mm": model["W"][i], "surface_flow": model["QS"][i],
                        "interflow": model["QI"][i], "groundwater": model["QG"][i],
                        "channel_inflow": model["Q_in"][i], "observed": observed[i],
                        "baseline": result["raw"][i], "rolling": result["forecast"][i]})
    write_rows("event4_hydrograph.csv", records)
    stats = []
    for name, (a, b) in {**windows, "whole_event": (0, len(times))}.items():
        for key in ("raw", "forecast"):
            errors = np.array(result[key][a:b]) - observed[a:b]
            stats.append({"window": name, "curve": key, "first": times[a], "last": times[b-1],
                          "n": b-a, "mean_error": errors.mean(), "mae": np.abs(errors).mean(),
                          "rmse": np.sqrt(np.mean(errors**2)), "sse": np.sum(errors**2),
                          "volume_error_m3": errors.sum() * service.settings["step_hours"] * 3600})
    write_rows("event4_windows.csv", stats)
    leads = []
    for i in (peak-1, peak, peak+1):
        limited = service.run("event4", correction=True, cutoff=times[i])["result"]
        for lag in (1, 2, 3):
            j = i + lag
            leads.append({"cutoff": times[i], "lead_hours": lag * service.settings["step_hours"], "valid_at": times[j],
                          "observed": observed[j], "baseline": limited["raw"][j],
                          "with_cutoff": limited["forecast"][j],
                          "error_before": limited["raw"][j]-observed[j],
                          "error_after": limited["forecast"][j]-observed[j]})
    write_rows("event4_cutoffs.csv", leads)


def threshold_windows(service):
    run = service.run("event2", ensemble=True)
    result = run["result"]
    event = run["snapshot"]["event"]
    times = result["times"]
    rows = []
    curves = []
    parameters = run["snapshot"]["parameters"]
    for member in result["members"]:
        curve = np.array(member["forecast"])
        rain = shifted(np.array(event["rain"]), member["factor"], member["lag"])
        first_rain = int(np.flatnonzero(rain)[0])
        hydrology = simulate(rain, event["em"], parameters, event["state"], settings=service.settings)
        initial_soil = sum(event["state"][layer] for layer in ("WU", "WL", "WD"))
        soil_before = hydrology["W"][first_rain-1] if first_rain else initial_soil
        curves.extend({"member": member["id"], "time": stamp, "forecast": flow}
                      for stamp, flow in zip(times, curve, strict=True))
        record = {"member": member["id"], "factor": member["factor"], "shift_steps": member["lag"],
                  "window_rain_mm": np.sum(rain), "rain_starts": times[first_rain],
                  "soil_before_rain_mm": soil_before,
                  "peak": member["peak"], "peak_time": times[int(curve.argmax())]}
        for threshold in result["thresholds"]:
            level = format(threshold["flow"], "g")
            hits = np.flatnonzero(curve >= threshold["flow"])
            record.update({f"first_{level}": times[hits[0]] if len(hits) else "",
                           f"last_{level}": times[hits[-1]] if len(hits) else "",
                           f"count_{level}": len(hits)})
        rows.append(record)
    write_rows("event2_thresholds.csv", rows)
    write_rows("event2_members.csv", curves)


def version_trial(service):
    parameters = service.plans()[0]["parameters"]
    raw = (ROOT / "data/events/event2.csv").read_text(encoding="utf-8-sig")
    state = service.event_detail("event2")["state"]
    records = []

    def record(label, run):
        records.append({"case": label, "run": run["id"], "version": run["snapshot"]["plan_version"],
                        "K": run["snapshot"]["parameters"]["K"], "WU": run["snapshot"]["event"]["state"]["WU"],
                        "peak": run["result"]["peak"], "peak_time": run["result"]["peak_time"],
                        "warning": run["result"]["warning"], "rmse": run["result"]["metrics"]["rmse"],
                        "snapshot_sha256": run["snapshot_hash"], "result_sha256": run["result_hash"]})

    for k in (0.90, 0.95):
        plan = service.save_plan("蒸发折算对照", {**parameters, "K": k})
        service.activate(plan["id"])
        run = service.run("event2")
        record("change_K", run)
        if k == 0.90:
            first = service.issue(run["id"], actor="reviewer")
            old_plan = plan["id"]
    service.delete_plan(old_plan)
    service.ingest("event2", raw, {**state, "WU": 0})
    record("change_initial_WU", service.run("event2"))
    match = service.replay(first["id"])
    assert match["match"] and match["result_hash"] == first["result_hash"]
    write_rows("version_trial.csv", records)
    (OUTPUT / "version_replay.json").write_text(json.dumps(match, indent=2) + "\n", encoding="utf-8")


def main():
    OUTPUT.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory() as directory:
        service = Service(Path(directory) / "case.sqlite3", ROOT / "data")
        service.seed()
        independent_event(service)
        threshold_windows(service)
        version_trial(service)


if __name__ == "__main__":
    from scripts.model_session import model_session
    with model_session():
        main()
