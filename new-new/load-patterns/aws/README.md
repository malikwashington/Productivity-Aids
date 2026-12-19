# load-patterns: aws (Glue)

`glue_load_job.py` follows `Utilities/glue-job-scaffold/job_template.py`: it reads a Glue Data Catalog
table, writes it to a Redshift landing table (preaction `DELETE`, never TRUNCATE), and runs the rendered
redshift load script as the connector's postactions.

```bash
python ../load_patterns.py render --spec spec.json --dialect redshift --out load.sql   # spec.source = landing table
aws s3 cp load.sql s3://<bucket>/glue/sql/load_orders.sql
# job arguments: job-parameters.example.json; deploy with Utilities/glue-job-scaffold/deploy_glue_jobs.py
```

The job refuses a script that contains TRUNCATE. Confirm how your connector version wraps pre/post
actions before treating landing + merge as one unit; the merge script is one transaction either way,
and a re-run is idempotent.

**Not executed** (needs a Glue runtime).
