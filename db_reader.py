import sqlite3
from typing import Any, Optional
from schema_config import (
    DB_PATH,
    COMPONENT_SCHEMA,
    compute_derived_for_type,
    format_inline_attributes,
)


# =====================================================================
# 1. CONNECTIONS & FULL BOTTOM-UP CRITICALITY MAINTENANCE
# =====================================================================

def get_readonly_connection() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.execute("PRAGMA query_only = ON;")
    return conn


def get_write_connection() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def update_all_criticalities(only_missing: bool = False) -> None:
    """
    Full bottom-up maintenance of 'criticality' across the entire graph:
      Step 1: Recomputes 'criticality' for all 'resource' nodes using schema_config.py.
      Step 2: Iteratively propagates MAX(children.criticality) up through 'sub-system'
              and 'system' assemblies until the entire DAG stabilizes.
    """
    with get_write_connection() as conn:
        cursor = conn.cursor()

        # Ensure criticality column exists
        cursor.execute("PRAGMA table_info(component)")
        existing_cols = {col[1] for col in cursor.fetchall()}
        if "criticality" not in existing_cols:
            cursor.execute("ALTER TABLE component ADD COLUMN criticality INTEGER")

        # Step 1: Update primary resources (leaves)
        res_query = "SELECT * FROM component WHERE component_type = 'resource'"
        if only_missing:
            res_query += " AND criticality IS NULL"

        cursor.execute(res_query)
        rows = cursor.fetchall()
        col_names = [desc[0] for desc in cursor.description]

        res_updated = 0
        for r in rows:
            row_dict = dict(zip(col_names, r))
            derived = compute_derived_for_type("resource", row_dict)
            cursor.execute(
                "UPDATE component SET criticality = ? WHERE id = ?",
                (derived.get("criticality"), row_dict["id"]),
            )
            res_updated += 1

        # Step 2: Bottom-up fixed-point iteration for all assemblies (sub-system & system)
        cursor.execute(
            "SELECT id, criticality FROM component WHERE component_type IN ('sub-system', 'system')"
        )
        assemblies = cursor.fetchall()

        changed = True
        assemblies_updated_ids: set[int] = set()
        while changed:
            changed = False
            for asm_id, current_crit in assemblies:
                if only_missing and current_crit is not None:
                    continue

                cursor.execute(
                    """
                    SELECT MAX(c.criticality)
                    FROM composition comp
                    JOIN component c ON comp.enfant_id = c.id
                    WHERE comp.parent_id = ?
                    """,
                    (asm_id,),
                )
                new_crit = cursor.fetchone()[0]

                if new_crit != current_crit:
                    cursor.execute(
                        "UPDATE component SET criticality = ? WHERE id = ?",
                        (new_crit, asm_id),
                    )
                    assemblies_updated_ids.add(asm_id)
                    changed = True

            # Refresh assembly states for the next propagation level
            if changed:
                cursor.execute(
                    "SELECT id, criticality FROM component WHERE component_type IN ('sub-system', 'system')"
                )
                assemblies = cursor.fetchall()

        conn.commit()

    print(
        f"\nSuccess: Criticality updated for {res_updated} resource(s) "
        f"and {len(assemblies_updated_ids)} system/sub-system assembly(ies)."
    )


# =====================================================================
# 2. CLI INPUT & FORMATTING HELPERS
# =====================================================================

def format_qty(quantity: Optional[int]) -> str:
    return f"{quantity}x" if quantity is not None else "[u]x"


def format_node_label(row_dict: dict[str, Any]) -> str:
    code = row_dict["code_name"]
    name = row_dict["name"]
    c_type = row_dict["component_type"]
    attrs_str = format_inline_attributes(c_type, row_dict)
    type_tag = " [SYSTEM]" if c_type == "system" else ""
    return f"[{code}] {name}{type_tag}{attrs_str}"


def prompt_menu(prompt_text: str, options: list[str]) -> int:
    print(f"\n{prompt_text}")
    for idx, option in enumerate(options, start=1):
        print(f"  [{idx}] {option}")

    while True:
        raw = input(f"Select an option (1-{len(options)}): ").strip()
        if raw.isdigit():
            choice_idx = int(raw)
            if 1 <= choice_idx <= len(options):
                return choice_idx - 1
        print(f"Invalid choice. Enter a number between 1 and {len(options)}.")


def fetch_component_dict(cursor: sqlite3.Cursor, comp_id: int) -> Optional[dict[str, Any]]:
    cursor.execute("SELECT * FROM component WHERE id = ?", (comp_id,))
    row = cursor.fetchone()
    if not row:
        return None
    col_names = [desc[0] for desc in cursor.description]
    return dict(zip(col_names, row))


def select_component(
    cursor: sqlite3.Cursor, prompt_text: str, allowed_types: Optional[list[str]] = None
) -> Optional[dict[str, Any]]:
    if allowed_types:
        placeholders = ",".join("?" for _ in allowed_types)
        cursor.execute(
            f"SELECT * FROM component WHERE component_type IN ({placeholders}) ORDER BY component_type, id",
            allowed_types,
        )
    else:
        cursor.execute("SELECT * FROM component ORDER BY component_type, id")

    rows = cursor.fetchall()
    if not rows:
        print("No matching components found in the database.")
        return None

    col_names = [desc[0] for desc in cursor.description]
    records = [dict(zip(col_names, r)) for r in rows]

    labels = [f"[{r['code_name']}] {r['name']} ({r['component_type']})" for r in records] + ["Cancel"]
    idx = prompt_menu(prompt_text, labels)
    if idx == len(records):
        return None
    return records[idx]


# =====================================================================
# 3. ANALYSIS QUERIES
# =====================================================================

def show_direct_relations(cursor: sqlite3.Cursor) -> None:
    comp = select_component(cursor, "Select a component to inspect its direct neighbors:")
    if not comp:
        return

    comp_id = comp["id"]
    code = comp["code_name"]
    name = comp["name"]
    c_type = comp["component_type"]

    print(f"\n=== Direct Relations for [{code}] {name} ({c_type}) ===")
    attrs_inline = format_inline_attributes(c_type, comp).strip(" ()")
    if attrs_inline:
        print(f"Attributes -> {attrs_inline}")

    cursor.execute(
        """
        SELECT p.code_name, p.name, p.component_type, comp.quantity
        FROM composition comp
        JOIN component p ON comp.parent_id = p.id
        WHERE comp.enfant_id = ?
        ORDER BY p.code_name
        """,
        (comp_id,),
    )
    parents = cursor.fetchall()
    print("\nDirect Parents (Used in):")
    if not parents:
        print("  - None (Root node)")
    else:
        for p_code, p_name, p_type, qty in parents:
            print(f"  - [{p_code}] {p_name} ({p_type}) -> requires {format_qty(qty)}")

    cursor.execute(
        """
        SELECT e.code_name, e.name, e.component_type, comp.quantity
        FROM composition comp
        JOIN component e ON comp.enfant_id = e.id
        WHERE comp.parent_id = ?
        ORDER BY e.code_name
        """,
        (comp_id,),
    )
    children = cursor.fetchall()
    print("\nDirect Children (Composed of):")
    if not children:
        print("  - None (Leaf node)")
    else:
        for e_code, e_name, e_type, qty in children:
            print(f"  - {format_qty(qty)} [{e_code}] {e_name} ({e_type})")
    print("=" * 55)


def show_all_linked_resources(cursor: sqlite3.Cursor) -> None:
    comp = select_component(
        cursor,
        "Select a system or sub-system to list all underlying resources:",
        allowed_types=["system", "sub-system"],
    )
    if not comp:
        return

    comp_id, code, name = comp["id"], comp["code_name"], comp["name"]

    res_cfg = COMPONENT_SCHEMA.get("resource", {})
    dynamic_cols = list(res_cfg.get("attributes", {}).keys()) + list(res_cfg.get("derived_metrics", {}).keys())
    select_dyn_sql = ", ".join(f"comp.{c}" for c in dynamic_cols)
    select_clause = f", {select_dyn_sql}" if select_dyn_sql else ""
    order_col = "comp.criticality DESC" if "criticality" in dynamic_cols else "comp.code_name"

    cursor.execute(
        f"""
        WITH RECURSIVE tree(enfant_id, total_qty) AS (
            SELECT enfant_id, quantity
            FROM composition
            WHERE parent_id = ?

            UNION ALL

            SELECT c.enfant_id,
                   CASE
                       WHEN t.total_qty IS NULL OR c.quantity IS NULL THEN NULL
                       ELSE t.total_qty * c.quantity
                   END
            FROM composition c
            JOIN tree t ON c.parent_id = t.enfant_id
        )
        SELECT comp.code_name,
               comp.name,
               COALESCE(SUM(t.total_qty), 0) AS known_qty,
               SUM(CASE WHEN t.total_qty IS NULL THEN 1 ELSE 0 END) AS unknown_branches
               {select_clause}
        FROM tree t
        JOIN component comp ON t.enfant_id = comp.id
        WHERE comp.component_type = 'resource'
        GROUP BY comp.id
        ORDER BY {order_col}, comp.code_name
        """,
        (comp_id,),
    )
    rows = cursor.fetchall()

    print(f"\n=== Total Primary Resources Required for [{code}] {name} ===")
    if not rows:
        print("  No primary resources linked yet.")
        return

    dyn_headers = [c.capitalize() for c in dynamic_cols]
    header_line = f"{'Code':<6} | {'Resource Name':<26} | {'Total Qty':<11}"
    if dyn_headers:
        header_line += " | " + " | ".join(f"{h:<8}" for h in dyn_headers)
    print(header_line)
    print("-" * len(header_line))

    for r in rows:
        r_code, r_name, known_qty, unknown_branches = r[0], r[1], r[2], r[3]
        dyn_vals = r[4:]

        if unknown_branches == 0:
            qty_str = f"{known_qty}x"
        elif known_qty == 0:
            qty_str = "[u]"
        else:
            qty_str = f"{known_qty}x + [u]"

        line = f"{r_code:<6} | {r_name:<26} | {qty_str:<11}"
        if dyn_vals:
            line += " | " + " | ".join(f"{(str(v) if v is not None else '-'):<8}" for v in dyn_vals)
        print(line)
    print("=" * len(header_line))


def show_all_linked_systems(cursor: sqlite3.Cursor) -> None:
    comp = select_component(
        cursor,
        "Select a resource or sub-system to find impacted root systems:",
        allowed_types=["resource", "sub-system"],
    )
    if not comp:
        return

    comp_id, code, name = comp["id"], comp["code_name"], comp["name"]

    cursor.execute(
        """
        WITH RECURSIVE ancestors(parent_id) AS (
            SELECT parent_id FROM composition WHERE enfant_id = ?
            UNION
            SELECT c.parent_id
            FROM composition c
            JOIN ancestors a ON c.enfant_id = a.parent_id
        )
        SELECT DISTINCT comp.code_name, comp.name, comp.criticality
        FROM ancestors a
        JOIN component comp ON a.parent_id = comp.id
        WHERE comp.component_type = 'system'
        ORDER BY comp.code_name
        """,
        (comp_id,),
    )
    systems = cursor.fetchall()

    print(f"\n=== Root Systems Depending on [{code}] {name} ===")
    if not systems:
        print("  No root system currently uses this component.")
    else:
        for s_code, s_name, s_crit in systems:
            crit_tag = f" (Max Criticality: {s_crit})" if s_crit is not None else ""
            print(f"  - [{s_code}] {s_name}{crit_tag}")
    print("=" * 55)


# =====================================================================
# 4. TERMINAL GRAPH VISUALIZATION
# =====================================================================

def print_subtree(
    cursor: sqlite3.Cursor,
    node_id: int,
    prefix: str,
    is_last: bool,
    qty: Optional[int],
    expanded_nodes: set[int],
    collapse_shared: bool = True,
) -> None:
    row_dict = fetch_component_dict(cursor, node_id)
    if not row_dict:
        return

    c_type = row_dict["component_type"]
    connector = "└── " if is_last else "├── "
    label = format_node_label(row_dict)

    already_expanded = collapse_shared and (node_id in expanded_nodes) and (c_type != "resource")
    suffix = "  <-- (already detailed above)" if already_expanded else ""

    print(f"{prefix}{connector}{format_qty(qty)} {label}{suffix}")

    if already_expanded:
        return

    expanded_nodes.add(node_id)

    cursor.execute(
        """
        SELECT comp.enfant_id, comp.quantity
        FROM composition comp
        JOIN component c ON comp.enfant_id = c.id
        WHERE comp.parent_id = ?
        ORDER BY c.code_name
        """,
        (node_id,),
    )
    children = cursor.fetchall()

    child_prefix = prefix + ("    " if is_last else "│   ")
    for idx, (child_id, child_qty) in enumerate(children):
        print_subtree(
            cursor,
            child_id,
            child_prefix,
            is_last=(idx == len(children) - 1),
            qty=child_qty,
            expanded_nodes=expanded_nodes,
            collapse_shared=collapse_shared,
        )


def display_root_tree(
    cursor: sqlite3.Cursor,
    root_dict: dict[str, Any],
    expanded_nodes: set[int],
    collapse_shared: bool = True,
) -> None:
    print(f"\n{format_node_label(root_dict)}")

    cursor.execute(
        """
        SELECT comp.enfant_id, comp.quantity
        FROM composition comp
        JOIN component c ON comp.enfant_id = c.id
        WHERE comp.parent_id = ?
        ORDER BY c.code_name
        """,
        (root_dict["id"],),
    )
    children = cursor.fetchall()
    if not children:
        print("└── (No children linked)")
    else:
        for idx, (child_id, child_qty) in enumerate(children):
            print_subtree(
                cursor,
                child_id,
                prefix="",
                is_last=(idx == len(children) - 1),
                qty=child_qty,
                expanded_nodes=expanded_nodes,
                collapse_shared=collapse_shared,
            )


def display_terminal_graph(cursor: sqlite3.Cursor) -> None:
    mode = prompt_menu(
        "Choose terminal visualization scope:",
        [
            "Full graph (all systems + unlinked elements)",
            "Single system or sub-system tree (full expansion)",
        ],
    )

    if mode == 1:
        comp = select_component(
            cursor,
            "Select the system or sub-system to visualize:",
            allowed_types=["system", "sub-system"],
        )
        if not comp:
            return
        print("\n" + "=" * 68)
        print(f"TREE VIEW: [{comp['code_name']}] {comp['name']}")
        print("=" * 68)
        display_root_tree(cursor, comp, expanded_nodes=set(), collapse_shared=False)
        print("\n" + "=" * 68)
        return

    def fetch_dicts(query: str) -> list[dict[str, Any]]:
        cursor.execute(query)
        rows = cursor.fetchall()
        cols = [d[0] for d in cursor.description]
        return [dict(zip(cols, r)) for r in rows]

    systems = fetch_dicts("SELECT * FROM component WHERE component_type = 'system' ORDER BY code_name")
    orphan_subsystems = fetch_dicts(
        "SELECT * FROM component WHERE component_type = 'sub-system' AND id NOT IN (SELECT enfant_id FROM composition) ORDER BY code_name"
    )
    orphan_resources = fetch_dicts(
        "SELECT * FROM component WHERE component_type = 'resource' AND id NOT IN (SELECT enfant_id FROM composition) ORDER BY code_name"
    )

    if not systems and not orphan_subsystems and not orphan_resources:
        print("Database is empty.")
        return

    print("\n" + "=" * 68)
    print("COMPLETE SPACE SYSTEMS ARCHITECTURE (TERMINAL VIEW)")
    print("=" * 68)
    expanded_nodes: set[int] = set()

    for sys_dict in systems:
        display_root_tree(cursor, sys_dict, expanded_nodes=expanded_nodes, collapse_shared=True)

    if orphan_subsystems:
        print("\n--- Unlinked Sub-Systems (No parent yet) ---")
        for sub_dict in orphan_subsystems:
            display_root_tree(cursor, sub_dict, expanded_nodes=expanded_nodes, collapse_shared=True)

    if orphan_resources:
        print("\n--- Unlinked Primary Resources ---")
        for res_dict in orphan_resources:
            print(f"  - {format_node_label(res_dict)}")

    print("\n" + "=" * 68)


# =====================================================================
# 5. MAIN ENTRY POINT
# =====================================================================

def main() -> None:
    print("=== Space Systems Analysis & Synthesis Tool ===")

    while True:
        choice = prompt_menu(
            "Select an analysis action:",
            [
                "Inspect direct parents & children of a component",
                "List all primary resources required for a component",
                "List all root systems impacted by a component",
                "Display visual tree/graph in terminal",
                "[MAINT] Recalculate all criticalities (resources + bottom-up roll-up)",
                "Exit program",
            ],
        )

        if choice in (0, 1, 2, 3):
            with get_readonly_connection() as conn:
                cursor = conn.cursor()
                if choice == 0:
                    show_direct_relations(cursor)
                elif choice == 1:
                    show_all_linked_resources(cursor)
                elif choice == 2:
                    show_all_linked_systems(cursor)
                elif choice == 3:
                    display_terminal_graph(cursor)
        elif choice == 4:
            mode = prompt_menu(
                "Choose criticality recalculation scope:",
                [
                    "Only nodes with missing (NULL) criticality",
                    "All nodes (recompute resources & roll-up max criticality)",
                    "Cancel",
                ],
            )
            if mode == 0:
                update_all_criticalities(only_missing=True)
            elif mode == 1:
                update_all_criticalities(only_missing=False)
        else:
            print("Exiting reader. Goodbye!")
            break


if __name__ == "__main__":
    main()