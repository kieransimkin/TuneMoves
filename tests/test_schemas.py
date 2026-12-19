"""Check that shipped interchange examples match the declared public schemas."""
import json
from pathlib import Path

from jsonschema import Draft202012Validator, FormatChecker

from tunemoves.core import load_project
from tunemoves.integrations.timeline import project_snapshot
from tunemoves.midi import import_midi

ROOT = Path(__file__).resolve().parents[1]


def test_shipped_interchange_examples_match_schemas():
    project = load_project(ROOT / "examples/first-sketch.tunemoves.json")
    imported = import_midi(ROOT / "examples/first-sketch.mid")
    schema = json.loads((ROOT / "schemas/project.schema.json").read_text())
    Draft202012Validator.check_schema(schema)
    validator = Draft202012Validator(schema, format_checker=FormatChecker())
    validator.validate(project.to_dict())
    validator.validate(imported.to_dict())
    display_schema = json.loads((ROOT / "schemas/timeline-snapshot.schema.json").read_text())
    Draft202012Validator.check_schema(display_schema)
    Draft202012Validator(display_schema).validate(project_snapshot(project))
    Draft202012Validator(display_schema).validate(
        json.loads((ROOT / "examples/first-sketch.timeline.json").read_text()))
