# Utilities

Small scripts with no common theme. Each one's header has its full usage.

| Script | What it does |
|---|---|
| `read-tabular/read-tabular.py` | Reads a whole xlsx, csv or tsv and fails if a large file yields almost no rows. Excel needs `openpyxl` |
| `../kit/markdown-checks/check-body-links.py` | Finds broken relative links in Markdown |
| `../kit/markdown-checks/check-freshness.py` | Lists Markdown files whose last-updated date is too old |
| `mdtable/mdtable.py` | Renders Markdown tables that also read as plain text |
| `glue-job-scaffold/` | A Glue job template, a deploy script, and `gen_docs.py` for a parameter sheet. `gen_docs.py` imports `../mdtable`, so copy both folders |
| `github-issues/create_github_issues.py` | Creates a GitHub issue per CSV row |
| `swatch/swatch.sh` | Watches a file in the terminal, with scrolling: `bash swatch/swatch.sh 30 <file>` |

`deploy_glue_jobs.py` and `create_github_issues.py` change live systems, but only with `--apply`; without it they print the commands. With `--apply`, `create_github_issues.py` skips rows whose issue already exists, so a re-run is safe.

Tests: `python3 -m unittest discover -s utilities/tests` from the repo root. They call neither GitHub nor AWS.
