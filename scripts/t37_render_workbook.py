"""Render the local workbook JSON; never call ARM or Azure Monitor."""
import json
from pathlib import Path


def workbook(spec):
    items = []
    for panel in spec["panels"]:
        items.append({"type": 3, "name": panel["id"], "content": {
            "version": "KqlItem/1.0", "title": panel["title"],
            "query": spec["base"] + "\n" + panel["tail"],
            "queryType": 0, "resourceType": "microsoft.operationalinsights/workspaces",
        }})
    if len({item["name"] for item in items}) != len(items):
        raise ValueError("duplicate workbook panel")
    return {"version": "Notebook/1.0", "items": items, "isLocked": False}


if __name__ == "__main__":
    path = Path(__file__).resolve().parents[1] / "infra/telemetry/t37-panels.json"
    print(json.dumps(workbook(json.loads(path.read_text())), indent=2))
