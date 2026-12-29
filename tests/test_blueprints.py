"""Ready-made automations must load in Home Assistant and use actions that exist."""

from pathlib import Path

import pytest

BLUEPRINTS = sorted((Path(__file__).parent.parent / "blueprints" / "automation" / "simson").glob("*.yaml"))


def test_the_ready_made_automations_are_there():
    assert [path.stem for path in BLUEPRINTS] == ["call_when_something_happens", "door_camera_address", "door_rings", "notify_incoming_call", "room_call_hooks", "sos_room_call"]


@pytest.mark.parametrize("path", BLUEPRINTS, ids=lambda path: path.stem)
async def test_a_blueprint_is_valid_once_filled_in(path, tmp_path):
    pytest.importorskip("homeassistant")
    import yaml
    from homeassistant.core import HomeAssistant
    from homeassistant.components.automation.config import AUTOMATION_BLUEPRINT_SCHEMA, PLATFORM_SCHEMA
    from homeassistant.components.blueprint import models
    from homeassistant.util.yaml import parse_yaml

    HomeAssistant(str(tmp_path))  # templates are checked against a running instance
    blueprint = models.Blueprint(parse_yaml(path.read_text(encoding="utf-8")), path=path.name, expected_domain="automation",
                                 schema=AUTOMATION_BLUEPRINT_SCHEMA)
    examples = {"secret_word": "gate-fixture-word", "number": "1201", "trigger_entity": "binary_sensor.button", "call": "sensor.hall_call", "screen": "media_player.tv", "room_call": "sensor.hall_call",
                "to": "1201", "from_extension": "1202", "door_phone": "1203", "on_start": [], "on_end": [],
                "calls_event": "event.calls", "notify_service": "notify.mobile_app_pixel", "room": "sensor.hall_call", "contacts": ["1201"]}
    filled = models.BlueprintInputs(blueprint, {"use_blueprint": {"path": path.name, "input": {
        key: examples[key] for key, spec in blueprint.inputs.items() if not spec or "default" not in spec}}})
    filled.validate()
    config = filled.async_substitute()
    assert PLATFORM_SCHEMA({**config, "alias": path.stem})
    services = (Path(__file__).parent.parent / "custom_components" / "simson" / "services.yaml").read_text(encoding="utf-8")
    described = yaml.safe_load(services)

    def used(node):
        if isinstance(node, dict):
            if str(node.get("action", "")).startswith("simson."):
                name = node["action"].split(".", 1)[1]
                assert name in described, name
                assert set(node.get("data", {})) <= set(described[name]["fields"]), name
            for value in node.values():
                used(value)
        elif isinstance(node, list):
            for value in node:
                used(value)

    used(yaml.safe_load(path.read_text(encoding="utf-8").replace("!input", "")))
