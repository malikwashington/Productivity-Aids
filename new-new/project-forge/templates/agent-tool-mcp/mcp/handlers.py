"""handlers.py - Python tools for the {{name}} MCP server (mcp_stdio.py --handlers mcp/handlers.py).

register(server) declares each tool with a JSON-Schema input; mcp_stdio validates the arguments
before a handler runs, so a handler only ever sees well-formed input. Read-only by default.
"""

CATALOGUE = {
    "A-100": {"name": "widget", "category": "parts", "in_stock": 42},
    "A-200": {"name": "gadget", "category": "parts", "in_stock": 0},
    "B-300": {"name": "gizmo", "category": "tools", "in_stock": 7},
}


def lookup_item(item_id):
    item = CATALOGUE.get(item_id)
    if item is None:
        raise KeyError(f"unknown item_id {item_id!r}; known: {', '.join(sorted(CATALOGUE))}")
    return dict(item, item_id=item_id)


def count_by_category():
    out = {}
    for item in CATALOGUE.values():
        out[item["category"]] = out.get(item["category"], 0) + 1
    return out


def register(server):
    server.tool(name="lookup_item", description="Look up one catalogue item by id (read-only).", input_schema={
        "type": "object", "properties": {"item_id": {"type": "string", "pattern": "^[A-Z]-[0-9]{3}$"}},
        "required": ["item_id"], "additionalProperties": False})(lookup_item)
    server.tool(name="count_by_category", description="Count catalogue items per category (read-only).",
                input_schema={"type": "object", "properties": {}, "additionalProperties": False})(count_by_category)
