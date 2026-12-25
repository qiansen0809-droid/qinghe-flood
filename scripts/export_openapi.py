"""Check the approved contracts by default. Use --write only for an intentional revision."""
import argparse
import json

from app.api import ROOT, app
from app.model_api import app as model


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--write", action="store_true", help="replace reviewed schemas with live definitions")
    args = parser.parse_args()
    for name, application in (("openapi", app), ("model-openapi", model)):
        path = ROOT / "docs" / f"{name}.json"
        schema = application.openapi()
        if args.write:
            path.write_bytes((json.dumps(schema, ensure_ascii=False, indent=2) + "\n").encode())
        elif schema != json.loads(path.read_text(encoding="utf-8")):
            raise SystemExit(f"{path.name} differs from the reviewed contract")
        print(f"{path.name}: {len(schema['paths'])} paths")


if __name__ == "__main__":
    main()
