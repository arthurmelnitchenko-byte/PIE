from typing import Any, Callable, Optional

DB_PATH = "space_systems.db"

# =====================================================================
# SINGLE SOURCE OF TRUTH: COMPONENT TYPES, ATTRIBUTES & DERIVED METRICS
# =====================================================================
# Supported input kinds:
#   - "int_range" : integer bounded by "min" and "max"
#   - "float_pos" : positive float (> 0)
#   - "int_pos"   : positive integer (> 0)
#   - "text"      : non-empty string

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
            # --- EXAMPLE: Uncomment below to add mass_kg to resources ---
            # "mass_kg": {
            #     "sql_type": "REAL",
            #     "input_kind": "float_pos",
            #     "label": "Unit mass (kg)",
            #     "short_label": "M",
            #     "unit": "kg",
            # },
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
        "attributes": {
            # Add system-specific attributes here if needed (e.g., orbit_type, target_mass)
        },
        "derived_metrics": {},
    },
    "sub-system": {
        "prefix": "SS",
        "attributes": {
            # Add sub-system-specific attributes here if needed (e.g., trl, power_w)
        },
        "derived_metrics": {},
    },
}


# =====================================================================
# SCHEMA INTROSPECTION HELPERS (DO NOT EDIT)
# =====================================================================

def get_all_dynamic_columns() -> dict[str, str]:
    """
    Collects all unique attribute and derived metric column names with their SQL types
    across all component types.
    """
    columns: dict[str, str] = {}
    for cfg in COMPONENT_SCHEMA.values():
        for attr_name, meta in cfg.get("attributes", {}).items():
            columns[attr_name] = meta["sql_type"]
        for metric_name, meta in cfg.get("derived_metrics", {}).items():
            columns[metric_name] = meta["sql_type"]
    return columns


def compute_derived_for_type(comp_type: str, attr_values: dict[str, Any]) -> dict[str, Any]:
    """Computes all derived metrics defined for a given component_type."""
    results: dict[str, Any] = {}
    derived_defs: dict[str, dict[str, Any]] = COMPONENT_SCHEMA[comp_type].get("derived_metrics", {})
    for metric_name, meta in derived_defs.items():
        formula: Callable[[dict[str, Any]], Any] = meta["formula"]
        results[metric_name] = formula(attr_values)
    return results


def format_inline_attributes(comp_type: str, row_dict: dict[str, Any]) -> str:
    """
    Formats all configured attributes and derived metrics of a component into a compact
    inline string for terminal trees and summaries (e.g. 'R:4/5, I:5/5, C:20').
    """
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