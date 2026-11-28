# Space Systems Architecture & Criticality Manager

A command-line interface (CLI) tool built with Python and SQLite to model, manage, and analyze multi-level Bills of Materials (BOM) and dependency trees for space systems.
Wikipedia BOM : https://en.wikipedia.org/wiki/Bill_of_materials
---

## Data Model Architecture

The hierarchy of a space system is not a strict tree, but a **Directed Acyclic Graph (DAG)**: a single sub-system or primary resource can be shared across multiple root systems (*cross-cutting trees*).
Wikipedia DAG : https://en.wikipedia.org/wiki/Directed_acyclic_graph

The SQLite database (`space_systems.db`) relies on two tables:

### 1. `component` (Unique Entity Catalog)
Each physical element is stored only once with an auto-incremented primary key and a sequential business code automatically generated based on its type.

| Column | Type | Constraints & Description |
| :--- | :--- | :--- |
| `id` | `INTEGER` | Auto-incremented primary key |
| `code_name` | `TEXT` | Unique code generated automatically (`S1`.. for *system*, `SS1`.. for *sub-system*, `R1`.. for *resource*) |
| `name` | `TEXT` | Case-insensitive unique name (`UNIQUE COLLATE NOCASE`) |
| `component_type` | `TEXT` | `'system'`, `'sub-system'`, or `'resource'` (terminal leaf node) |
| `risk` | `INTEGER` | Risk level between `1` and `5` (only applicable to `'resource'`) |
| `impact` | `INTEGER` | Impact level between `1` and `5` (only applicable to `'resource'`) |
| `criticality` | `INTEGER` | Derived indicator computed using the formula $Risk \times Impact$ |

### 2. `composition` (Directed Graph Edges)
Models parent-child relationships and their associated quantities.

| Column | Type | Constraints & Description |
| :--- | :--- | :--- |
| `parent_id` | `INTEGER` | Foreign key referencing `component(id)` (`system` or `sub-system` only) |
| `enfant_id` | `INTEGER` | Foreign key referencing `component(id)` (`ON DELETE RESTRICT` to protect components currently in use) |
| `quantity` | `INTEGER` | Strictly positive integer (`> 0`) or `NULL` (displayed as `[u]` when the quantity is still unknown) |

### Application-Enforced Integrity Rules
* **Strict Assembly Homogeneity:** A parent component can only contain a single type of child (either exclusively `sub-system` items or exclusively `resource` items). Once the first child is linked, the child type is locked for that assembly.
* **Cycle Prevention:** Before each insertion into `composition`, an upward recursive SQL query (`WITH RECURSIVE`) ensures no logical loop ($A \rightarrow B \rightarrow A$) can be created.
* **Terminal Leaves:** A `resource` can never be assigned as a parent.

---

## Project Structure

The codebase follows the Command-Query Separation principle, splitting raw data mutations from read-only analytical queries:

```text
├── db_writer.py        # Creation, linking, editing, and deletion (Write CRUD)
├── db_reader.py        # Recursive queries, terminal visualization, and criticality maintenance (Read & Analysis)
├── space_systems.db    # SQLite database (automatically generated on first run)
└── README.md           # Project documentation