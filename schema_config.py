from typing import Any, Callable, Optional

DB_PATH = "space_systems.db"

# =====================================================================
# SINGLE SOURCE OF TRUTH: COMPONENT TYPES, ATTRIBUTES & DERIVED METRICS
# =====================================================================

COMPONENT_SCHEMA: dict[str, dict[str, Any]] = {
    "resource": {
        "prefix": "R",
        "attributes": {
            "risk": {
                "sql_type": "INTEGER",
                "input_kind": "int_range",
                "min": 1,
                "max": 5,
                "label": "Risk level",
                "short_label": "R",
                "unit": "/5",
            },
            "impact": {
                "sql_type": "INTEGER",
                "input_kind": "int_range",
                "min": 1,
                "max": 5,
                "label": "Impact level",
                "short_label": "I",
                "unit": "/5",
            },
        },
        "derived_metrics": {
            "criticality": {
                "sql_type": "INTEGER",
                "short_label": "C",
                "formula": lambda attrs: (
                    attrs["risk"] * attrs["impact"]
                    if attrs.get("risk") is not None and attrs.get("impact") is not None
                    else None
                ),
            }
        },
    },
    "system": {
        "prefix": "S",
        "attributes": {},
        "derived_metrics": {
            "criticality": {
                "sql_type": "INTEGER",
                "short_label": "C",
                # Computed dynamically as MAX(children.criticality) during graph updates
                "formula": lambda attrs: attrs.get("criticality"),
            }
        },
    },
    "sub-system": {
        "prefix": "SS",
        "attributes": {},
        "derived_metrics": {
            "criticality": {
                "sql_type": "INTEGER",
                "short_label": "C",
                # Computed dynamically as MAX(children.criticality) during graph updates
                "formula": lambda attrs: attrs.get("criticality"),
            }
        },
    },
}


# =====================================================================
# SCHEMA INTROSPECTION HELPERS (DO NOT EDIT)
# =====================================================================

def get_all_dynamic_columns() -> dict[str, str]:
    columns: dict[str, str] = {}
    for cfg in COMPONENT_SCHEMA.values():
        for attr_name, meta in cfg.get("attributes", {}).items():
            columns[attr_name] = meta["sql_type"]
        for metric_name, meta in cfg.get("derived_metrics", {}).items():
            columns[metric_name] = meta["sql_type"]
    return columns


def compute_derived_for_type(comp_type: str, attr_values: dict[str, Any]) -> dict[str, Any]:
    results: dict[str, Any] = {}
    derived_defs: dict[str, dict[str, Any]] = COMPONENT_SCHEMA[comp_type].get("derived_metrics", {})
    for metric_name, meta in derived_defs.items():
        formula: Callable[[dict[str, Any]], Any] = meta["formula"]
        results[metric_name] = formula(attr_values)
    return results


def format_inline_attributes(comp_type: str, row_dict: dict[str, Any]) -> str:
    cfg = COMPONENT_SCHEMA.get(comp_type, {})
    parts: list[str] = []

    for attr_name, meta in cfg.get("attributes", {}).items():
        val = row_dict.get(attr_name)
        if val is not None:
            short = meta.get("short_label", attr_name)
            unit = meta.get("unit", "")
            parts.append(f"{short}:{val}{unit}")

    for metric_name, meta in cfg.get("derived_metrics", {}).items():
        val = row_dict.get(metric_name)
        if val is not None:
            short = meta.get("short_label", metric_name)
            parts.append(f"{short}:{val}")

    return f" ({', '.join(parts)})" if parts else ""