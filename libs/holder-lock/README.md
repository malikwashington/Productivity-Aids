# holder-lock

The one cross-process lock file. Package `holder_lock`, no dependencies, standard library only.

| Name | What it does |
|---|---|
| `lock.HolderLock(path, timeout=...)` | A context manager. It takes `path` for one process at a time, on this host or a shared filesystem. A held lock is broken only when it names this host and a process that is no longer running; age alone never breaks a live holder's lock. |

Consumers: llm-audit (the log append), llm-client (budget reserve and settle) and deploy-evidence (the ledger append). Each finds the lib by name (`resolve("holder-lock", start=HERE)`). `tests/test_lock.py` fails if any `_holderlock.py` copy returns under `new-new/`.

`tests/_libpath.py` is a copy of `libs/ground-rules/tests/_libpath.py` (drift group `libpath`). It is the registry bootstrap that lets a lib's tests import the lib by name.
