"""
tests/test_schemas.py

Decision-Making Resolution Agent — tool-schema contract tests.
Author: Kritarth Keshari

The model only ever sees the schemas in schemas.py (never the code in tools.py),
and guardrails.py validates the model's tool arguments against them. So a
malformed schema silently breaks validation for real traffic. These tests lock
the schema collection into the shape the rest of the system relies on.
"""

from schemas import TOOL_SCHEMAS

EXPECTED_TOOLS = {
    "lookup_order",
    "check_inventory",
    "initiate_exchange",
    "request_return",
    "process_refund",
    "notify_customer",
}


def test_all_six_tools_are_defined():
    names = {s["name"] for s in TOOL_SCHEMAS}
    assert names == EXPECTED_TOOLS


def test_tool_names_are_unique():
    names = [s["name"] for s in TOOL_SCHEMAS]
    assert len(names) == len(set(names))


def test_every_schema_has_the_required_top_level_keys():
    for schema in TOOL_SCHEMAS:
        assert "name" in schema
        assert "description" in schema and schema["description"].strip()
        assert "input_schema" in schema


def test_every_input_schema_is_a_well_formed_object():
    for schema in TOOL_SCHEMAS:
        input_schema = schema["input_schema"]
        assert input_schema["type"] == "object"
        assert isinstance(input_schema.get("properties", {}), dict)
        assert isinstance(input_schema.get("required", []), list)


def test_required_fields_are_a_subset_of_declared_properties():
    # A field cannot be "required" if it is not even a declared property.
    for schema in TOOL_SCHEMAS:
        props = set(schema["input_schema"].get("properties", {}))
        required = set(schema["input_schema"].get("required", []))
        assert required <= props, f"{schema['name']} requires undeclared fields"
