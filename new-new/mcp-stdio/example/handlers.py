"""handlers.py - example Python tool handlers for mcp_stdio.py (--handlers example/handlers.py).

A handlers file exposes register(server) and uses the @server.tool decorator. Return a str, a
JSON-able dict/list, or a list of MCP content items. Raise to report isError to the model.
"""


def register(server):
    @server.tool(description="Add two numbers.", input_schema={
        "type": "object",
        "properties": {"a": {"type": "number"}, "b": {"type": "number"}},
        "required": ["a", "b"], "additionalProperties": False})
    def add_numbers(a, b):
        return {"sum": a + b}

    @server.tool(description="Count words and characters in a text.", input_schema={
        "type": "object", "properties": {"text": {"type": "string", "maxLength": 10000}},
        "required": ["text"], "additionalProperties": False})
    def word_count(text):
        print("this print goes to stderr, never into the protocol stream")
        return {"words": len(text.split()), "chars": len(text)}

    @server.tool(description="Append a line to a local notes file (WRITE tool: hidden unless "
                             "allow_write_tools is true).", read_only=False,
                 annotations={"destructiveHint": False, "idempotentHint": False},
                 input_schema={"type": "object", "properties": {"line": {"type": "string", "maxLength": 500}},
                               "required": ["line"], "additionalProperties": False})
    def append_note(line):
        import os
        path = os.path.join(str(server.base_dir), "notes.txt")
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(line + "\n")
        return "appended"
