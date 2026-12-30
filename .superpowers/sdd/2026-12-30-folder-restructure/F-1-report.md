# F-1 report
Changed `_mdtable_dir` in `utilities/glue-job-scaffold/gen_docs.py`: `os.path.realpath(__file__)` -> `os.path.abspath(__file__)` (one line). The registry walk and the `../mdtable` fallback both start beside the script as invoked.
Checks: utilities suite via `python3` and `/usr/bin/python3`: Ran 23, OK on both. `python3 -B gen_docs.py` prints its usage.
