"""Exercise the data-directory overrides independently of the web service."""
from pathlib import Path
import json
from shutil import copytree

import numpy as np
import pytest

from app.config import load_settings
from app.engine import forecast
from app.quality import inspect_event
from app.xaj_model import route

DATA = Path(__file__).resolve().parents[1] / "data"


def test_basin_controls_quality_and_routing(tmp_path):
    root = copytree(DATA, tmp_path / "data")
    basin = root / "basin_info.csv"
    text = basin.read_text(encoding="utf-8-sig")
    text = text.replace("青岭0.22, 石林0.18", "青岭0.32, 石林0.08")
    text = text.replace("流域面积 F,2000,", "流域面积 F,1500,")
    basin.write_text(text, encoding="utf-8")
    settings = load_settings(root)
    raw = (root / "events/event4.csv").read_text(encoding="utf-8-sig")
    event = inspect_event(raw, settings["initial_state"], settings)
    # At noon on 29 August, the two gauges read 51.3 and 39.0 mm.
    assert event["rain"][10] == pytest.approx(40.017 + 0.1 * (51.3 - 39.0))
    flows = route([1.0], [0.0], [0.0], 0.0, 0.0, 0.0,
                  {"CS": 0, "CI": 0, "CG": 0}, settings)
    assert flows[0][0] == pytest.approx(1500 / (3.6 * 6))
    basin.write_text(text.replace("数据时段长 Δt,6,", "数据时段长 Δt,3,"), encoding="utf-8")
    assert inspect_event(raw, settings["initial_state"], load_settings(root))["quality"] == "blocked"
    basin.write_text(text.replace("青岭0.32", "青岭0.42"), encoding="utf-8")
    with pytest.raises(ValueError, match="泰森权重"):
        load_settings(root)


def test_forecast_uses_frozen_gain_and_warning_rules(tmp_path):
    root = copytree(DATA, tmp_path / "data")
    runtime = root / "runtime.json"
    controls = json.loads(runtime.read_text(encoding="utf-8"))
    runtime.write_text(json.dumps({**controls, "gain": 0}), encoding="utf-8")
    settings = load_settings(root)
    data = (root / "events/event4.csv").read_text(encoding="utf-8-sig")
    snapshot = {
        "event": inspect_event(data, settings["initial_state"], settings),
        "settings": settings, "cutoff": None, "correction": True, "ensemble": False,
        "parameters": json.loads((root / "frozen_parameters.json").read_text(encoding="utf-8"))["parameters"],
        "thresholds": [{"level": "试验警戒", "flow": 400}],
    }
    first = forecast(snapshot)
    np.testing.assert_allclose(first["forecast"], first["raw"], rtol=0, atol=1e-10)
    assert first["warning"] == "试验警戒"
    runtime.write_text(json.dumps({**controls, "gain": 1}), encoding="utf-8")
    revised = forecast({**snapshot, "settings": load_settings(root)})
    assert revised["forecast"] != first["forecast"]
    assert forecast(snapshot) == first
