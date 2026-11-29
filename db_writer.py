import sqlite3
from typing import Any, Optional
from schema_config import (
    DB_PATH,
    COMPONENT_SCHEMA,
    get_all_dynamic_columns,
    compute_derived_for_type,
)


# =====================================================================
# 1. DATABASE INITIALIZATION & CRITICALITY ROLL-UP
# =====================================================================

def get_connection() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.execute("PRAGMA foreign_keys = ON;")
    return conn


def init_db() -> None:
    valid_types_sql = ", ".join(f"'{t}'" for t in COMPONENT_SCHEMA.keys())
    dynamic_cols = get_all_dynamic_columns()

    with get_connection() as conn:
        cursor = conn.cursor()

        col_defs = [
            "id INTEGER PRIMARY KEY AUTOINCREMENT",
            "code_name TEXT UNIQUE NOT NULL",
            "name TEXT UNIQUE COLLATE NOCASE NOT NULL",
            f"component_type TEXT NOT NULL CHECK (component_type IN ({valid_types_sql}))",
        ]
        for col_name, sql_type in dynamic_cols.items():
            col_defs.append(f"{col_name} {sql_type}")

        cursor.execute(f"CREATE TABLE IF NOT EXISTS component ({', '.join(col_defs)})")

        cursor.execute("PRAGMA table_info(component)")
        existing_cols = {col[1] for col in cursor.fetchall()}
        for col_name, sql_type in dynamic_cols.items():
            if col_name not in existing_cols:
                cursor.execute(f"ALTER TABLE component ADD COLUMN {col_name} {sql_type}")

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


def propagate_criticality_upwards(cursor: sqlite3.Cursor, node_id: int) -> None:
    """
    Recalculates criticality for 'node_id' (if it is a system/sub-system) as MAX(children.criticality),
    then recursively propagates the update up to all ancestor assemblies.
    """
    cursor.execute("SELECT component_type FROM component WHERE id = ?", (node_id,))
    row = cursor.fetchone()
    if not row:
        return

    comp_type = row[0]
    if comp_type in ("system", "sub-system"):
        cursor.execute(
            """
            SELECT MAX(c.criticality)
            FROM composition comp
            JOIN component c ON comp.enfant_id = c.id
            WHERE comp.parent_id = ?
            """,
            (node_id,),
        )
        max_crit = cursor.fetchone()[0]
        cursor.execute(
            "UPDATE component SET criticality = ? WHERE id = ?",
            (max_crit, node_id),
        )

    # Propagate to all direct parents of this node
    cursor.execute("SELECT parent_id FROM composition WHERE enfant_id = ?", (node_id,))
    for (parent_id,) in cursor.fetchall():
        propagate_criticality_upwards(cursor, parent_id)


# =====================================================================
# 2. DYNAMIC CLI INPUT & DISPLAY HELPERS
# =====================================================================

def format_qty(quantity: Optional[int]) -> str:
    return f"{quantity}x" if quantity is not None else "[u]x"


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


def prompt_unique_name(
    cursor: sqlite3.Cursor,
    prompt_text: str,
    default: Optional[str] = None,
    exclude_id: Optional[int] = None,
) -> str:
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
            cursor.execute("SELECT 1 FROM component WHERE LOWER(name) = LOWER(?)", (value,))

        if cursor.fetchone() is not None:
            print(f"Error: '{value}' already exists in the database. Choose another name.")
            continue

        return value


def prompt_dynamic_attribute(
    attr_name: str, meta: dict[str, Any], default: Any = None, is_edit: bool = False
) -> Any:
    label = meta.get("label", attr_name)
    kind = meta["input_kind"]
    default_suffix = f" [{default}]" if (is_edit and default is not None) else ""

    while True:
        if kind == "int_range":
            min_v, max_v = meta["min"], meta["max"]
            raw = input(f"Enter {label} ({min_v}-{max_v}){default_suffix}: ").strip()
            if not raw and is_edit:
                return default
            try:
                val = int(raw)
                if min_v <= val <= max_v:
                    return val
                print(f"Value must be between {min_v} and {max_v}.")
            except ValueError:
                print("Invalid input. Enter a valid integer.")

        elif kind == "int_pos":
            raw = input(f"Enter {label} (integer > 0){default_suffix}: ").strip()
            if not raw and is_edit:
                return default
            if raw.isdigit() and int(raw) > 0:
                return int(raw)
            print("Invalid input. Enter an integer greater than 0.")

        elif kind == "float_pos":
            raw = input(f"Enter {label} (number > 0){default_suffix}: ").strip().replace(",", ".")
            if not raw and is_edit:
                return default
            try:
                val = float(raw)
                if val > 0:
                    return val
                print("Value must be strictly greater than 0.")
            except ValueError:
                print("Invalid input. Enter a valid number.")

        elif kind == "text":
            raw = input(f"Enter {label}{default_suffix}: ").strip()
            if not raw and is_edit:
                return default
            if raw:
                return raw
            print("Value cannot be empty.")

        else:
            raise ValueError(f"Unsupported input_kind '{kind}' in schema_config.py")


def prompt_quantity_or_unknown(
    prompt_text: str, default: Optional[int] = None, has_default: bool = False
) -> Optional[int]:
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
    prefix = COMPONENT_SCHEMA[component_type]["prefix"]
    cursor.execute("SELECT code_name FROM component WHERE component_type = ?", (component_type,))
    max_num = 0
    for (code,) in cursor.fetchall():
        if code.startswith(prefix) and code[len(prefix):].isdigit():
            max_num = max(max_num, int(code[len(prefix):]))
    return f"{prefix}{max_num + 1}"


def batch_add_components() -> None:
    types = list(COMPONENT_SCHEMA.keys())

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

            attr_defs = COMPONENT_SCHEMA[comp_type].get("attributes", {})
            attr_values: dict[str, Any] = {}
            for attr_name, meta in attr_defs.items():
                attr_values[attr_name] = prompt_dynamic_attribute(attr_name, meta)

            derived_values = compute_derived_for_type(comp_type, attr_values)
            code_name = generate_code_name(cursor, comp_type)

            all_fields: dict[str, Any] = {
                "code_name": code_name,
                "name": name,
                "component_type": comp_type,
                **attr_values,
                **derived_values,
            }
            cols_sql = ", ".join(all_fields.keys())
            placeholders_sql = ", ".join("?" for _ in all_fields)

            cursor.execute(
                f"INSERT INTO component ({cols_sql}) VALUES ({placeholders_sql})",
                list(all_fields.values()),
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
    with get_connection() as conn:
        cursor = conn.cursor()
        cursor.execute("SELECT * FROM component ORDER BY component_type, id")
        rows = cursor.fetchall()
        if not rows:
            print("\nDatabase is empty. Nothing to edit.")
            return

        col_names = [desc[0] for desc in cursor.description]
        records = [dict(zip(col_names, r)) for r in rows]

        labels = [f"[{r['code_name']}] {r['name']} ({r['component_type']})" for r in records] + ["Cancel"]
        idx = prompt_menu("Select a component to edit or delete:", labels)
        if idx == len(records):
            return

        target = records[idx]
        comp_id = target["id"]
        code_name = target["code_name"]
        current_name = target["name"]
        comp_type = target["component_type"]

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

        attr_defs = COMPONENT_SCHEMA.get(comp_type, {}).get("attributes", {})
        new_attr_values: dict[str, Any] = {}
        for attr_name, meta in attr_defs.items():
            new_attr_values[attr_name] = prompt_dynamic_attribute(
                attr_name, meta, default=target.get(attr_name), is_edit=True
            )

        update_fields: dict[str, Any] = {"name": new_name, **new_attr_values}

        if comp_type == "resource":
            derived_values = compute_derived_for_type(comp_type, new_attr_values)
            update_fields.update(derived_values)

        set_clause = ", ".join(f"{col} = ?" for col in update_fields.keys())
        values = list(update_fields.values()) + [comp_id]

        cursor.execute(f"UPDATE component SET {set_clause} WHERE id = ?", values)

        # If a resource's risk/impact changed, propagate new criticality up the graph
        if comp_type == "resource":
            propagate_criticality_upwards(cursor, comp_id)

        conn.commit()
        print_component_summary(cursor, comp_id, "Component Updated")


# =====================================================================
# 4. CREATE & EDIT COMPOSITIONS (WITH AUTO CRITICALITY PROPAGATION)
# =====================================================================

def get_locked_child_type(cursor: sqlite3.Cursor, parent_id: int) -> Optional[str]:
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
    locked_type = get_locked_child_type(cursor, parent_id)
    if locked_type:
        print(f"\nNote: [{parent_code}] {parent_name} already contains '{locked_type}' items (homogeneous rule).")
        allowed_child_type = locked_type
    else:
        type_options = [t for t in COMPONENT_SCHEMA.keys() if t != "system"]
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
        # Automatically recalculate parent & ancestors criticality after linking
        propagate_criticality_upwards(cursor, parent_id)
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
    cursor.execute("SELECT criticality FROM component WHERE id = ?", (parent_id,))
    updated_crit = cursor.fetchone()[0]

    print(f"\n=== Composition Summary for [{parent_code}] {parent_name} ({added_count} added) ===")
    print(f"Updated Max Criticality: {updated_crit if updated_crit is not None else 'N/A'}")
    if not children:
        print("  (No children linked)")
    else:
        for c_code, c_name, qty in children:
            print(f"  - {format_qty(qty)} [{c_code}] {c_name}")
    print("=" * 55)


def interactive_link_workflow() -> None:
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
            # Recalculate parent & ancestors criticality after removing a child
            propagate_criticality_upwards(cursor, parent_id)
            conn.commit()
            print(f"Removed link between [{p_code}] {p_name} and [{c_code}] {c_name}. Criticality updated.")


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
                "[ADD] Add new components",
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