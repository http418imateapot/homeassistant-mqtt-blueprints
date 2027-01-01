"""Exercise the YAML templates with stubbed state and area lookups."""
import ast
import json
import re

import pytest
from jinja2 import Environment, StrictUndefined

from test_blueprint_contracts import RECEIVER, UPLOADER, load_blueprint


@pytest.fixture(scope="module")
def env():
    engine = Environment(undefined=StrictUndefined)
    engine.tests["match"] = lambda value, pattern: bool(re.match(pattern, value))
    engine.globals.update(
        area_id=lambda entity: "desk" if entity == "light.a" else "hall",
        area_entities=lambda area: ["light.a"] if area in ("desk", "hall") else [],
    )
    return engine


def render_vars(env, templates, **ctx):
    # Approximate HA's native collection rendering between variable assignments.
    for name, template in templates.items():
        value = env.from_string(template).render(ctx).strip()
        try:
            ctx[name] = ast.literal_eval(value)
        except (ValueError, SyntaxError):
            ctx[name] = value
    return ctx


@pytest.fixture(scope="module")
def receiver():
    return load_blueprint(RECEIVER)["action"][0]["choose"][0]["sequence"]


def receive(env, receiver, payload):
    return render_vars(
        env, receiver[0]["variables"], trigger={"payload_json": payload},
        _command_domains=["all"], _command_areas=["desk"], _all_command_areas=False,
    )


@pytest.mark.parametrize("target,allowed", [
    ({"entity_id": "light.a"}, True),
    ({"entity_id": ["light.a"], "area_id": "desk"}, True),
    ({"area_id": ["desk"]}, True),
    ({"area_id": "hall", "entity_id": "light.a"}, False),
    ({"entity_id": ["light.a", "light.b"]}, False),
    ({"entity_id": "switch.a"}, False),
    ({"entity_id": {"light.a": True}}, False),
    ({"entity_id": []}, False),
    ({"entity_id": ["light.a", None]}, False),
    ({"area_id": {"desk": True}}, False),
    ({"entity_id": "light.a", "device_id": "other"}, False),
    ({}, False), ([], False), (None, False), ("{}", False),
])
def test_target(env, receiver, target, allowed):
    payload = dict(schema="v2", service="light.turn_on", target=target, data={})
    assert receive(env, receiver, payload)["_v2_allowed"] is allowed


@pytest.mark.parametrize("change", [
    {"data": []}, {"data": None}, {"data": "{}"}, {"data": {"area_id": "hall"}},
    {"service": []}, {"service": "light."}, {"schema": "v3"},
    {"service": "script.run", "target": {"entity_id": "script.x"}},
])
def test_invalid_envelope(env, receiver, change):
    payload = dict(schema="v2", service="light.turn_on", target={"entity_id": "light.a"})
    assert not receive(env, receiver, payload)["_v2_allowed"]
    result = receive(env, receiver, payload | change)
    assert not result["_v2_allowed"] and not result["_v1_payload_mapping"]


def test_legacy_pairs(env, receiver):
    assert not receive(env, receiver, [])["_v1_payload_mapping"]
    payload = {"light.a": {"power": "on"}, "light.b": [], "schema": "v1"}
    ctx = receive(env, receiver, payload)
    variables = receiver[2]["choose"][2]["sequence"][1]["variables"]
    assert render_vars(env, variables, **ctx)["parsed_keys"] == ["light.a"]


@pytest.fixture(scope="module")
def uploader():
    return load_blueprint(UPLOADER)


def test_entity_filters(uploader):
    for key, field in uploader["blueprint"]["input"].items():
        if key.endswith("_entities"):
            selector = field["selector"]["entity"]
            assert selector["multiple"] is True
            assert selector["filter"] == [{"domain": key.removesuffix("_entities")}]


def test_nested_service_data(env, receiver):
    data = {"rgb_color": [255, 0, 0], "brightness": 0}
    payload = dict(schema="v2", service="light.turn_on", target={"entity_id": "light.a"}, data=data)
    ctx = receive(env, receiver, payload)
    assert ctx["_v2_allowed"] and ctx["_data"] == data


@pytest.mark.parametrize("domain,attrs,fields", [
    ("sensor", dict(device_class="temperature", state_class="measurement",
                    unit_of_measurement="°C"),
     dict(device_class="temperature", state_class="measurement", unit_of_measurement="°C")),
    ("sensor", dict(device_class="enum", options=["1", "2"], state_class="total"),
     dict(device_class="enum", options=["1", "2"])),
    ("sensor", dict(device_class="enum", options={"a": 1}), {}),
    ("binary_sensor", dict(device_class="door", state_class="total"),
     dict(device_class="door", payload_on="on", payload_off="off")),
    ("cover", dict(device_class="blind"), {}),
])
def test_discovery(env, uploader, domain, attrs, fields):
    seq = uploader["action"][0]["repeat"]["sequence"]
    entity = domain + ".a"
    ctx = render_vars(env, seq[0]["variables"], repeat={"item": entity},
                      area_name=lambda _: None, state_attr=lambda e, k: attrs.get(k),
                      _base_topic="test", _discovery_prefix="ha")
    template = seq[1]["choose"][0]["sequence"][0]["data"]["payload"]
    config = json.loads(env.from_string(template).render(ctx))
    assert config["origin"]["sw_version"] == (UPLOADER.parent / "VERSION").read_text().strip()
    component = "binary_sensor" if domain == "binary_sensor" else "sensor"
    assert config["default_entity_id"] == f"{component}.{domain}_a"
    assert config["unique_id"] == f"mqtt_bridge_{domain}_a"
    assert "object_id" not in config
    keys = {"device_class", "state_class", "unit_of_measurement", "options", "payload_on", "payload_off"}
    assert {k: config[k] for k in keys & config.keys()} == fields
    template = env.from_string(config["value_template"])
    item = dict(entity=entity, name="state", value="on")
    assert template.render(value_json=dict(telemetries=[item])) == "on"
    assert template.render(value_json=dict(telemetries=[])) == ""
    other = dict(item, entity=domain + ".other")
    assert template.render(value_json=dict(telemetries=[other]), this={"state": "off"}) == "off"
    assert template.render(value_json=dict(telemetries=[item]), this={"state": "off"}) == "on"
    assert template.render(value_json=dict(telemetries=[dict(item, value=0)]), this={"state": "4"}) == "0"


def test_native_telemetry(env, uploader):
    from datetime import datetime, timezone

    seq = uploader["action"][3]["repeat"]["sequence"]
    group = {"area": None, "domain": "sensor", "items": [
        dict(domain="sensor", entity="sensor." + suffix) for suffix in ("a", "b", "c")
    ]}
    ctx = render_vars(env, seq[0]["variables"], repeat={"item": group},
                      trigger={"id": "heartbeat"}, utcnow=lambda: datetime.now(timezone.utc),
                      states={"sensor.a": "3", "sensor.b": "unknown", "sensor.c": "01"}.get,
                      state_attr=lambda e, k: "enum" if e == "sensor.c" and k == "device_class" else None)
    template = seq[1]["choose"][0]["sequence"][0]["data"]["payload"]
    result = json.loads(env.from_string(template).render(ctx))
    assert [item["value"] for item in result["telemetries"]] == [3, None, "01"]
