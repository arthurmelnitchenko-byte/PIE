import sqlite3
from typing import Optional

DB_PATH = "space_systems.db"


# =====================================================================
# 1. CONNECTIONS & DERIVED METRIC CALCULATION
# =====================================================================

def get_readonly_connection() -> sqlite3.Connection:
    """Opens a SQLite connection in strict read-only query mode for analysis."""
    conn = sqlite3.connect(DB_PATH)
    conn.execute("PRAGMA query_only = ON;")
    return conn


def get_write_connection() -> sqlite3.Connection:
    """Opens a standard SQLite connection solely for derived metric maintenance."""
    conn = sqlite3.connect(DB_PATH)
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def compute_criticality(risk: Optional[int], impact: Optional[int]) -> Optional[int]:
    """
    Centralized criticality formula (derived analysis indicator).
    Modify this single function if the evaluation formula changes.
    """
    if risk is None or impact is None:
        return None
    return risk * impact


def update_criticality(only_missing: bool = False) -> int:
    """
    On-demand maintenance function to compute/update the derived 'criticality'
    column for primary resources in the database.

    Args:
        only_missing: True -> only updates resources where criticality IS NULL.
                      False -> recalculates all resources (e.g., after a formula change).
    Returns:
        Number of updated resource records.
    """
    with get_write_connection() as conn:
        cursor = conn.cursor()

        # Ensure the column exists even if the DB was created before criticality was introduced
        cursor.execute("PRAGMA table_info(component)")
        existing_cols = [col[1] for col in cursor.fetchall()]
        if "criticality" not in existing_cols:
            cursor.execute("ALTER TABLE component ADD COLUMN criticality INTEGER")

        query = "SELECT id, risk, impact FROM component WHERE component_type = 'resource'"
        if only_missing:
            query += " AND criticality IS NULL"

        cursor.execute(query)
        resources = cursor.fetchall()

        for res_id, risk, impact in resources:
            new_crit = compute_criticality(risk, impact)
            cursor.execute(
                "UPDATE component SET criticality = ? WHERE id = ?",
                (new_crit, res_id),
            )
        conn.commit()

    print(f"\nSuccess: Criticality updated for {len(resources)} resource(s).")
    return len(resources)


# =====================================================================
# 2. CLI INPUT & FORMATTING HELPERS
# =====================================================================

def format_qty(quantity: Optional[int]) -> str:
    return f"{quantity}x" if quantity is not None else "[u]x"


def format_node_label(
    code: str,
    name: str,
    c_type: str,
    risk: Optional[int],
    impact: Optional[int],
    criticality: Optional[int],
) -> str:
    if c_type == "resource":
        crit_str = str(criticality) if criticality is not None else "?"
        return f"[{code}] {name} (R:{risk}/5, I:{impact}/5, C:{crit_str})"
    if c_type == "system":
        return f"[{code}] {name} [SYSTEM]"
    return f"[{code}] {name}"


def prompt_menu(prompt_text: str, options: list[str]) -> int:
    """Displays a numbered menu and returns the 0-based index of the chosen option."""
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


def select_component(
    cursor: sqlite3.Cursor, prompt_text: str, allowed_types: Optional[list[str]] = None
) -> Optional[tuple]:
    """Lists components (optionally filtered by type) and returns the selected row."""
    if allowed_types:
        placeholders = ",".join("?" for _ in allowed_types)
        cursor.execute(
            f"""
            SELECT id, code_name, name, component_type, risk, impact, criticality
            FROM component
            WHERE component_type IN ({placeholders})
            ORDER BY component_type, id
            """,
            allowed_types,
        )
    else:
        cursor.execute(
            """
            SELECT id, code_name, name, component_type, risk, impact, criticality
            FROM component
            ORDER BY component_type, id
            """
        )

    components = cursor.fetchall()
    if not components:
        print("No matching components found in the database.")
        return None

    labels = [f"[{c[1]}] {c[2]} ({c[3]})" for c in components] + ["Cancel"]
    idx = prompt_menu(prompt_text, labels)
    if idx == len(components):
        return None
    return components[idx]


# =====================================================================
# 3. ANALYSIS QUERIES
# =====================================================================

def show_direct_relations(cursor: sqlite3.Cursor) -> None:
    """Displays immediate parents and immediate children of a selected component."""
    comp = select_component(cursor, "Select a component to inspect its direct neighbors:")
    if not comp:
        return

    comp_id, code, name, c_type, risk, impact, crit = comp
    print(f"\n=== Direct Relations for [{code}] {name} ({c_type}) ===")
    if c_type == "resource":
        crit_str = str(crit) if crit is not None else "Not calculated"
        print(f"Attributes -> Risk: {risk}/5 | Impact: {impact}/5 | Criticality: {crit_str}")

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
    """Recursively aggregates all primary resources required by a system or sub-system."""
    comp = select_component(
        cursor,
        "Select a system or sub-system to list all underlying resources:",
        allowed_types=["system", "sub-system"],
    )
    if not comp:
        return

    comp_id, code, name, _, _, _, _ = comp

    cursor.execute(
        """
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
               comp.risk,
               comp.impact,
               comp.criticality,
               COALESCE(SUM(t.total_qty), 0) AS known_qty,
               SUM(CASE WHEN t.total_qty IS NULL THEN 1 ELSE 0 END) AS unknown_branches
        FROM tree t
        JOIN component comp ON t.enfant_id = comp.id
        WHERE comp.component_type = 'resource'
        GROUP BY comp.id, comp.code_name, comp.name, comp.risk, comp.impact, comp.criticality
        ORDER BY comp.criticality DESC, comp.impact DESC, comp.code_name
        """,
        (comp_id,),
    )
    resources = cursor.fetchall()

    print(f"\n=== Total Primary Resources Required for [{code}] {name} ===")
    if not resources:
        print("  No primary resources linked yet.")
        return

    print(f"{'Code':<6} | {'Resource Name':<26} | {'Total Qty':<11} | {'Risk':<4} | {'Impact':<6} | {'Crit.':<5}")
    print("-" * 74)
    for r_code, r_name, r_risk, r_impact, r_crit, known_qty, unknown_branches in resources:
        if unknown_branches == 0:
            qty_str = f"{known_qty}x"
        elif known_qty == 0:
            qty_str = "[u]"
        else:
            qty_str = f"{known_qty}x + [u]"
        crit_str = str(r_crit) if r_crit is not None else "-"
        print(f"{r_code:<6} | {r_name:<26} | {qty_str:<11} | {r_risk:<4} | {r_impact:<6} | {crit_str:<5}")
    print("=" * 74)


def show_all_linked_systems(cursor: sqlite3.Cursor) -> None:
    """Recursively finds all root systems impacted by a resource or sub-system."""
    comp = select_component(
        cursor,
        "Select a resource or sub-system to find impacted root systems:",
        allowed_types=["resource", "sub-system"],
    )
    if not comp:
        return

    comp_id, code, name, _, _, _, _ = comp

    cursor.execute(
        """
        WITH RECURSIVE ancestors(parent_id) AS (
            SELECT parent_id FROM composition WHERE enfant_id = ?
            UNION
            SELECT c.parent_id
            FROM composition c
            JOIN ancestors a ON c.enfant_id = a.parent_id
        )
        SELECT DISTINCT comp.code_name, comp.name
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
        for s_code, s_name in systems:
            print(f"  - [{s_code}] {s_name}")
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
    """Recursively renders a subtree using pure ASCII/Unicode tree connectors."""
    cursor.execute(
        "SELECT code_name, name, component_type, risk, impact, criticality FROM component WHERE id = ?",
        (node_id,),
    )
    row = cursor.fetchone()
    if not row:
        return

    code, name, c_type, risk, impact, crit = row
    connector = "└── " if is_last else "├── "
    label = format_node_label(code, name, c_type, risk, impact, crit)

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
    root_row: tuple,
    expanded_nodes: set[int],
    collapse_shared: bool = True,
) -> None:
    root_id, code, name, c_type, risk, impact, crit = root_row
    print(f"\n{format_node_label(code, name, c_type, risk, impact, crit)}")

    cursor.execute(
        """
        SELECT comp.enfant_id, comp.quantity
        FROM composition comp
        JOIN component c ON comp.enfant_id = c.id
        WHERE comp.parent_id = ?
        ORDER BY c.code_name
        """,
        (root_id,),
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
    """Renders either the full DAG forest or a single selected tree in the terminal."""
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
        print(f"TREE VIEW: [{comp[1]}] {comp[2]}")
        print("=" * 68)
        display_root_tree(cursor, comp, expanded_nodes=set(), collapse_shared=False)
        print("\n" + "=" * 68)
        return

    cursor.execute(
        """
        SELECT id, code_name, name, component_type, risk, impact, criticality
        FROM component WHERE component_type = 'system' ORDER BY code_name
        """
    )
    systems = cursor.fetchall()

    cursor.execute(
        """
        SELECT id, code_name, name, component_type, risk, impact, criticality
        FROM component
        WHERE component_type = 'sub-system' AND id NOT IN (SELECT enfant_id FROM composition)
        ORDER BY code_name
        """
    )
    orphan_subsystems = cursor.fetchall()

    cursor.execute(
        """
        SELECT id, code_name, name, component_type, risk, impact, criticality
        FROM component
        WHERE component_type = 'resource' AND id NOT IN (SELECT enfant_id FROM composition)
        ORDER BY code_name
        """
    )
    orphan_resources = cursor.fetchall()

    if not systems and not orphan_subsystems and not orphan_resources:
        print("Database is empty.")
        return

    print("\n" + "=" * 68)
    print("COMPLETE SPACE SYSTEMS ARCHITECTURE (TERMINAL VIEW)")
    print("=" * 68)
    expanded_nodes: set[int] = set()

    for sys_row in systems:
        display_root_tree(cursor, sys_row, expanded_nodes=expanded_nodes, collapse_shared=True)

    if orphan_subsystems:
        print("\n--- Unlinked Sub-Systems (No parent yet) ---")
        for sub_row in orphan_subsystems:
            display_root_tree(cursor, sub_row, expanded_nodes=expanded_nodes, collapse_shared=True)

    if orphan_resources:
        print("\n--- Unlinked Primary Resources ---")
        for _, code, name, c_type, risk, impact, crit in orphan_resources:
            print(f"  - {format_node_label(code, name, c_type, risk, impact, crit)}")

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
                "[MAINT] Recalculate resource criticalities",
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
                    "Only resources with missing (NULL) criticality",
                    "All resources (overwrite with current formula)",
                    "Cancel",
                ],
            )
            if mode == 0:
                update_criticality(only_missing=True)
            elif mode == 1:
                update_criticality(only_missing=False)
        else:
            print("Exiting reader. Goodbye!")
            break


if __name__ == "__main__":
    main()