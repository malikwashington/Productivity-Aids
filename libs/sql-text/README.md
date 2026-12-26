# sql-text

The one SQL comment stripper. Package `sql_text`, no dependencies, standard library only.

| Function | What it does |
|---|---|
| `strip.strip_comments(sql)` | Removes `--` and `/* */` comments. String literals and quoted identifiers are kept, so `'--'` inside a value survives. Its output feeds report-pin's pinned text hash, so it must stay byte-identical. |
| `strip.blank_literals(sql)` | Removes comments and replaces string literals and quoted identifiers (`'..'`, `".."`, `` `..` ``, `[..]`) with ` x `, so only keywords remain for read-only checks. |

Consumers: `strip_comments` for report-pin, catalog-diff and sql-migrate; `blank_literals` for dq-assert, recon and agent-loop. Call them through the module (`from sql_text import strip`, then `strip.blank_literals(...)`), so a test can patch the function in one place.

`tests/_libpath.py` is a copy of `libs/ground-rules/tests/_libpath.py` (drift group `libpath`). It is the registry bootstrap that lets a lib's tests import the lib by name.
