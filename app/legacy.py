"""Map products issued before settings were stored to their archived configuration."""
import json
from pathlib import Path


def settings_for(snapshot):
    if "settings" in snapshot:
        return snapshot["settings"]
    archive = Path(__file__).resolve().parents[1] / "data" / "legacy_settings.json"
    return json.loads(archive.read_text(encoding="utf8"))["settings"]


def replay_input(snapshot):
    if "settings" in snapshot:
        return snapshot
    archive = Path(__file__).resolve().parents[1] / "data" / "legacy_settings.json"
    legacy = json.loads(archive.read_text(encoding="utf8"))
    if snapshot["engine_hash"] != legacy["engine_hash"]:
        raise ValueError("旧产品的计算版本未知，请使用原版本回放")
    # This release changed the transport. The archived result digest still has
    # to match every value after recalculation with the original basin settings.
    return {**snapshot, "settings": legacy["settings"], "engine_hash": None}
