import sqlite3
from typing import Optional

DB_PATH = "space_systems.db"


# =====================================================================
# 1. DATABASE INITIALIZATION & MAINTENANCE FUNCTIONS
# =====================================================================

def get_connection() -> sqlite3.Connection:
    """Opens a SQLite connection with foreign key constraints enforced."""
    conn = sqlite3.connect(DB_PATH)
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def compute_criticality(risk: Optional[int], impact: Optional[int]) -> Optional[int]:
    """Centralized criticality formula for primary resources."""
    if risk is None or impact is None:
        return None
    return risk * impact


def init_db() -> None:
    """Creates tables and safely migrates legacy schemas without data loss."""
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("""
            CREATE TABLE IF NOT EXISTS component (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                code_name TEXT UNIQUE NOT NULL,
                name TEXT UNIQUE COLLATE NOCASE NOT NULL,
                component_type TEXT NOT NULL CHECK (component_type IN ('resource', 'system', 'sub-system')),
                risk INTEGER CHECK (risk IS NULL OR (risk >= 1 AND risk <= 5)),
                impact INTEGER CHECK (impact IS NULL OR (impact >= 1 AND impact <= 5)),
                criticality INTEGER
            )
        """)

        cursor.execute("PRAGMA table_info(component)")
        comp_cols = [col[1] for col in cursor.fetchall()]
        if "criticality" not in comp_cols:
            cursor.execute("ALTER TABLE component ADD COLUMN criticality INTEGER")

        cursor.execute("PRAGMA table_info(composition)")
        composition_cols = cursor.fetchall()
        qty_col = next((col for col in composition_cols if col[1] == "quantity"), None)

        if qty_col and qty_col[3] == 1:
            cursor.execute("ALTER TABLE composition RENAME TO composition_old")
            cursor.execute("""
                CREATE TABLE composition (
                    parent_id INTEGER NOT NULL REFERENCES component(id) ON DELETE CASCADE,
                    enfant_id INTEGER NOT NULL REFERENCES component(id) ON DELETE RESTRICT,
                    quantity INTEGER CHECK (quantity IS NULL OR quantity > 0),
                    PRIMARY KEY (parent_id, enfant_id),
                    CONSTRAINT no_self_reference CHECK (parent_id <> enfant_id)
                )
            """)
            cursor.execute("""
                INSERT INTO composition (parent_id, enfant_id, quantity)
                SELECT parent_id, enfant_id, quantity FROM composition_old
            """)
            cursor.execute("DROP TABLE composition_old")
        else:
            cursor.execute("""
                CREATE TABLE IF NOT EXISTS composition (
                    parent_id INTEGER NOT NULL REFERENCES component(id) ON DELETE CASCADE,
                    enfant_id INTEGER NOT NULL REFERENCES component(id) ON DELETE RESTRICT,
                    quantity INTEGER CHECK (quantity IS NULL OR quantity > 0),
                    PRIMARY KEY (parent_id, enfant_id),
                    CONSTRAINT no_self_reference CHECK (parent_id <> enfant_id)
                )
            """)
        conn.commit()


def update_criticality(only_missing: bool = False) -> int:
    """
    On-demand utility function to calculate/update the 'criticality' column
    for resources in the database.

    Args:
        only_missing: True -> only updates resources where criticality IS NULL.
                      False -> recalculates all resources (e.g. after a formula change).
    Returns:
        Number of updated records.
    """
    with get_connection() as conn:
        cursor = conn.cursor()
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

    print(f"Criticality updated for {len(resources)} resource(s).")
    return len(resources)


# =====================================================================
# 2. CLI INPUT & DISPLAY HELPERS
# =====================================================================

def format_qty(quantity: Optional[int]) -> str:
    return f"{quantity}x" if quantity is not None else "[u]x"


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


def prompt_unique_name(
    cursor: sqlite3.Cursor,
    prompt_text: str,
    default: Optional[str] = None,
    exclude_id: Optional[int] = None,
) -> str:
    """Loops until a non-empty, case-insensitively unique component name is entered."""
    while True:
        suffix = f" [{default}]" if default is not None else ""
        value = input(f"{prompt_text}{suffix}: ").strip()

        if not value:
            if default is not None:
                value = default
            else:
                print("Name cannot be empty.")
                continue

        if exclude_id is not None:
            cursor.execute(
                "SELECT 1 FROM component WHERE LOWER(name) = LOWER(?) AND id != ?",
                (value, exclude_id),
            )
        else:
            cursor.execute(
                "SELECT 1 FROM component WHERE LOWER(name) = LOWER(?)",
                (value,),
            )

        if cursor.fetchone() is not None:
            print(f"Error: '{value}' already exists in the database. Choose another name.")
            continue

        return value


def prompt_int_range(
    prompt_text: str, min_val: int, max_val: int, default: Optional[int] = None
) -> int:
    """Loops until an integer within [min_val, max_val] is entered."""
    while True:
        suffix = f" [{default}]" if default is not None else ""
        raw = input(f"{prompt_text} ({min_val}-{max_val}){suffix}: ").strip()
        if not raw and default is not None:
            return default
        try:
            num = int(raw)
            if min_val <= num <= max_val:
                return num
            print(f"Value must be between {min_val} and {max_val}.")
        except ValueError:
            print("Invalid input. Enter a valid integer.")


def prompt_quantity_or_unknown(
    prompt_text: str, default: Optional[int] = None, has_default: bool = False
) -> Optional[int]:
    """Loops until a strictly positive integer (> 0) or 'u' (unknown -> None) is entered."""
    default_label = ""
    if has_default:
        default_display = str(default) if default is not None else "u"
        default_label = f" [{default_display}]"

    while True:
        raw = input(f"{prompt_text} (integer > 0 or 'u' if unknown){default_label}: ").strip().lower()
        if not raw and has_default:
            return default
        if raw == "u":
            return None
        if raw.isdigit() and int(raw) > 0:
            return int(raw)
        print("Invalid input. Enter a positive integer (e.g., 2) or 'u'.")


def print_component_summary(cursor: sqlite3.Cursor, component_id: int, title: str) -> None:
    """Dynamically prints all non-null columns of a component."""
    cursor.execute("SELECT * FROM component WHERE id = ?", (component_id,))
    row = cursor.fetchone()
    if not row:
        return
    col_names = [desc[0] for desc in cursor.description]

    print(f"\n=== {title} ===")
    for col, val in zip(col_names, row):
        if val is not None:
            print(f"  - {col.replace('_', ' ').capitalize()}: {val}")
    print("=" * (len(title) + 8))


# =====================================================================
# 3. CREATE & EDIT COMPONENTS
# =====================================================================

def generate_code_name(cursor: sqlite3.Cursor, component_type: str) -> str:
    """Generates the next sequential code_name (R1.., S1.., SS1..)."""
    prefix_map = {"resource": "R", "system": "S", "sub-system": "SS"}
    prefix = prefix_map[component_type]

    cursor.execute("SELECT code_name FROM component WHERE component_type = ?", (component_type,))
    max_num = 0
    for (code,) in cursor.fetchall():
        if code.startswith(prefix) and code[len(prefix):].isdigit():
            max_num = max(max_num, int(code[len(prefix):]))
    return f"{prefix}{max_num + 1}"


def batch_add_components() -> None:
    """Continuously adds new components until 'Exit' is chosen."""
    types = ["resource", "system", "sub-system"]

    with get_connection() as conn:
        cursor = conn.cursor()
        while True:
            choice_idx = prompt_menu(
                "Select component type to add (or Exit):",
                types + ["Exit to main menu"],
            )
            if choice_idx == len(types):
                break

            comp_type = types[choice_idx]
            name = prompt_unique_name(cursor, f"Enter {comp_type} name")

            risk: Optional[int] = None
            impact: Optional[int] = None
            criticality: Optional[int] = None

            if comp_type == "resource":
                risk = prompt_int_range("Enter risk level", 1, 5)
                impact = prompt_int_range("Enter impact level", 1, 5)
                criticality = compute_criticality(risk, impact)

            code_name = generate_code_name(cursor, comp_type)
            cursor.execute(
                """
                INSERT INTO component (code_name, name, component_type, risk, impact, criticality)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                (code_name, name, comp_type, risk, impact, criticality),
            )
            new_id = cursor.lastrowid
            conn.commit()

            if new_id is not None:
                print_component_summary(cursor, new_id, "Component Created")

                if comp_type in ("system", "sub-system"):
                    link_now = prompt_menu(
                        f"Do you want to link children to [{code_name}] {name} right now?",
                        ["Yes, link children now", "No, continue"],
                    )
                    if link_now == 0:
                        link_children_to_parent(cursor, conn, new_id, code_name, name)


def edit_or_delete_component() -> None:
    """Edits attributes or deletes an existing component."""
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT id, code_name, name, component_type, risk, impact, criticality
            FROM component
            ORDER BY component_type, id
            """
        )
        components = cursor.fetchall()
        if not components:
            print("\nDatabase is empty. Nothing to edit.")
            return

        labels = [f"[{c[1]}] {c[2]} ({c[3]})" for c in components] + ["Cancel"]
        idx = prompt_menu("Select a component to edit or delete:", labels)
        if idx == len(components):
            return

        comp_id, code_name, current_name, comp_type, current_risk, current_impact, _ = components[idx]

        action = prompt_menu(
            f"Action for [{code_name}] {current_name} ({comp_type}):",
            ["Edit attributes", "Delete component", "Cancel"],
        )
        if action == 2:
            return

        if action == 1:
            try:
                cursor.execute("DELETE FROM component WHERE id = ?", (comp_id,))
                conn.commit()
                print(f"Success: [{code_name}] {current_name} deleted.")
            except sqlite3.IntegrityError:
                print(
                    f"Error: Cannot delete [{code_name}] because it is currently used as a child "
                    "in one or more compositions. Remove those composition links first."
                )
            return

        print(f"\nEditing [{code_name}] - Press Enter to keep current value:")
        new_name = prompt_unique_name(
            cursor, "New name", default=current_name, exclude_id=comp_id
        )

        new_risk: Optional[int] = None
        new_impact: Optional[int] = None
        new_crit: Optional[int] = None

        if comp_type == "resource":
            new_risk = prompt_int_range("New risk level", 1, 5, default=current_risk)
            new_impact = prompt_int_range("New impact level", 1, 5, default=current_impact)
            new_crit = compute_criticality(new_risk, new_impact)

        cursor.execute(
            """
            UPDATE component
            SET name = ?, risk = ?, impact = ?, criticality = ?
            WHERE id = ?
            """,
            (new_name, new_risk, new_impact, new_crit, comp_id),
        )
        conn.commit()
        print_component_summary(cursor, comp_id, "Component Updated")


# =====================================================================
# 4. CREATE & EDIT COMPOSITIONS (HIERARCHY LINKS)
# =====================================================================

def get_locked_child_type(cursor: sqlite3.Cursor, parent_id: int) -> Optional[str]:
    """Returns the existing child type if the parent already has children, else None."""
    cursor.execute(
        """
        SELECT DISTINCT c.component_type
        FROM composition comp
        JOIN component c ON comp.enfant_id = c.id
        WHERE comp.parent_id = ?
        """,
        (parent_id,),
    )
    row = cursor.fetchone()
    return row[0] if row else None


def would_create_cycle(cursor: sqlite3.Cursor, parent_id: int, child_id: int) -> bool:
    """Checks via recursive CTE if linking child_id under parent_id creates a cycle."""
    if parent_id == child_id:
        return True
    cursor.execute(
        """
        WITH RECURSIVE ancestors(id) AS (
            SELECT parent_id FROM composition WHERE enfant_id = ?
            UNION
            SELECT c.parent_id
            FROM composition c
            JOIN ancestors a ON c.enfant_id = a.id
        )
        SELECT 1 FROM ancestors WHERE id = ?
        """,
        (parent_id, child_id),
    )
    return cursor.fetchone() is not None


def link_children_to_parent(
    cursor: sqlite3.Cursor,
    conn: sqlite3.Connection,
    parent_id: int,
    parent_code: str,
    parent_name: str,
) -> None:
    """Loops to link homogeneous children to a specific parent until 'Exit' is chosen."""
    locked_type = get_locked_child_type(cursor, parent_id)
    if locked_type:
        print(f"\nNote: [{parent_code}] {parent_name} already contains '{locked_type}' items (homogeneous rule).")
        allowed_child_type = locked_type
    else:
        type_options = ["sub-system", "resource"]
        type_idx = prompt_menu(
            f"Select the single component type that [{parent_code}] {parent_name} will contain:",
            type_options,
        )
        allowed_child_type = type_options[type_idx]

    added_count = 0
    while True:
        cursor.execute(
            """
            SELECT id, code_name, name
            FROM component
            WHERE component_type = ?
              AND id != ?
              AND id NOT IN (SELECT enfant_id FROM composition WHERE parent_id = ?)
            ORDER BY id
            """,
            (allowed_child_type, parent_id, parent_id),
        )
        valid_candidates = [
            cand for cand in cursor.fetchall()
            if not would_create_cycle(cursor, parent_id, cand[0])
        ]

        if not valid_candidates:
            print(f"\nNo more eligible '{allowed_child_type}' components available for [{parent_code}].")
            break

        menu_options = [f"[{c[1]}] {c[2]}" for c in valid_candidates] + ["Exit (finish adding children)"]
        choice_idx = prompt_menu(
            f"Select a '{allowed_child_type}' to add to [{parent_code}] (or Exit):",
            menu_options,
        )

        if choice_idx == len(valid_candidates):
            break

        child_id, child_code, child_name = valid_candidates[choice_idx]
        quantity = prompt_quantity_or_unknown(f"Quantity of [{child_code}] {child_name}")

        cursor.execute(
            "INSERT INTO composition (parent_id, enfant_id, quantity) VALUES (?, ?, ?)",
            (parent_id, child_id, quantity),
        )
        conn.commit()
        added_count += 1
        print(f"Linked: {format_qty(quantity)} [{child_code}] {child_name}")

    cursor.execute(
        """
        SELECT c.code_name, c.name, comp.quantity
        FROM composition comp
        JOIN component c ON comp.enfant_id = c.id
        WHERE comp.parent_id = ?
        ORDER BY c.code_name
        """,
        (parent_id,),
    )
    children = cursor.fetchall()
    print(f"\n=== Composition Summary for [{parent_code}] {parent_name} ({added_count} added) ===")
    if not children:
        print("  (No children linked)")
    else:
        for c_code, c_name, qty in children:
            print(f"  - {format_qty(qty)} [{c_code}] {c_name}")
    print("=" * 55)


def interactive_link_workflow() -> None:
    """Lets the user pick an assembly and link children to it."""
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT id, code_name, name, component_type
            FROM component
            WHERE component_type IN ('system', 'sub-system')
            ORDER BY component_type, id
            """
        )
        parents = cursor.fetchall()
        if not parents:
            print("\nNo 'system' or 'sub-system' found. Create components first.")
            return

        labels = [f"[{p[1]}] {p[2]} ({p[3]})" for p in parents] + ["Cancel"]
        idx = prompt_menu("Select a parent assembly to populate:", labels)
        if idx == len(parents):
            return

        p_id, p_code, p_name, _ = parents[idx]
        link_children_to_parent(cursor, conn, p_id, p_code, p_name)


def edit_or_delete_composition() -> None:
    """Updates quantity (including 'u') or deletes a parent-child composition link."""
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute(
            """
            SELECT comp.parent_id, p.code_name, p.name,
                   comp.enfant_id, e.code_name, e.name, e.component_type,
                   comp.quantity
            FROM composition comp
            JOIN component p ON comp.parent_id = p.id
            JOIN component e ON comp.enfant_id = e.id
            ORDER BY p.code_name, e.code_name
            """
        )
        links = cursor.fetchall()
        if not links:
            print("\nNo composition links exist in the database.")
            return

        labels = [
            f"[{r[1]}] {r[2]}  --->  {format_qty(r[7])} [{r[4]}] {r[5]} ({r[6]})"
            for r in links
        ] + ["Cancel"]
        idx = prompt_menu("Select a composition link to modify:", labels)
        if idx == len(links):
            return

        parent_id, p_code, p_name, child_id, c_code, c_name, _, current_qty = links[idx]
        action = prompt_menu(
            f"Action for link [{p_code}] -> [{c_code}]:",
            ["Update quantity", "Remove link", "Cancel"],
        )
        if action == 2:
            return

        if action == 0:
            new_qty = prompt_quantity_or_unknown(
                "Enter new quantity", default=current_qty, has_default=True
            )
            cursor.execute(
                "UPDATE composition SET quantity = ? WHERE parent_id = ? AND enfant_id = ?",
                (new_qty, parent_id, child_id),
            )
            conn.commit()
            print(f"Updated: [{p_code}] {p_name} now requires {format_qty(new_qty)} [{c_code}] {c_name}.")
        else:
            cursor.execute(
                "DELETE FROM composition WHERE parent_id = ? AND enfant_id = ?",
                (parent_id, child_id),
            )
            conn.commit()
            print(f"Removed link between [{p_code}] {p_name} and [{c_code}] {c_name}.")


# =====================================================================
# 5. MAIN ENTRY POINT
# =====================================================================

def main() -> None:
    init_db()
    print("=== Space Systems Database Builder & Editor ===")

    while True:
        action = prompt_menu(
            "Select a database write/edit operation:",
            [
                "[ADD] Add new components (resources, sub-systems, systems)",
                "[ADD] Link children to a system or sub-system",
                "[EDIT] Edit or delete a component",
                "[EDIT] Edit quantity or remove a composition link",
                "Exit program",
            ],
        )

        if action == 0:
            batch_add_components()
        elif action == 1:
            interactive_link_workflow()
        elif action == 2:
            edit_or_delete_component()
        elif action == 3:
            edit_or_delete_composition()
        else:
            print("Exiting editor. Goodbye!")
            break


if __name__ == "__main__":
    main()