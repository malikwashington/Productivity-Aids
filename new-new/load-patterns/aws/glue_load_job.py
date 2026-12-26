"""Glue (Spark) job: land a source into a Redshift staging table, then apply a load-patterns script.

NOT EXECUTED here (needs a Glue runtime); follows the glue-job-scaffold module's job_template.py.

Render the SQL offline, upload it, and pass its S3 path:
    python load_patterns.py render --spec spec.json --dialect redshift --run-id '<run>' --out load.sql
    aws s3 cp load.sql s3://<bucket>/glue/sql/load_<table>.sql

The spec's "source" must be the landing table this job writes (e.g. landing.orders); the rendered
script de-duplicates it into a temp stage and merges into the target in one transaction.

Job arguments (job-parameters JSON):
  --glue_connection_name  Glue connection to Redshift
  --src_database          Glue Data Catalog database of the source
  --src_table             Glue Data Catalog table of the source
  --landing_table         Redshift landing table, schema-qualified (= spec "source"; must exist)
  --load_sql_s3           s3:// path of the rendered redshift load script
  --temp_dir              s3:// staging prefix for the Redshift COPY
  --redshift_iam_role     role Redshift assumes to read temp_dir

Conventions carried over from the scaffold:
  - every method re-raises; the entry point prints the traceback and sys.exit(1), so a failure marks
    the run FAILED (a swallowed exception reports SUCCEEDED);
  - the landing preaction is DELETE, never TRUNCATE (Redshift TRUNCATE commits implicitly);
  - the load script runs as the connector's postactions, after the COPY into landing. The script has
    its own BEGIN/COMMIT; confirm how your connector version wraps pre/postactions before relying on
    landing + merge being one unit (the merge itself is one transaction either way, and a re-run is
    idempotent).
"""
import logging
import sys
import traceback

from awsglue.context import GlueContext
from awsglue.dynamicframe import DynamicFrame
from awsglue.utils import getResolvedOptions
from pyspark.context import SparkContext

logger = logging.getLogger("Glue_log")
logger.setLevel(logging.INFO)
_stream = logging.StreamHandler(sys.stdout)
logger.addHandler(_stream)

sc = SparkContext.getOrCreate()
glueContext = GlueContext(sc)
spark = glueContext.spark_session


class LoadJob:

    def set_arguments(self):
        a = getResolvedOptions(sys.argv, ["glue_connection_name", "src_database", "src_table", "landing_table",
                                          "load_sql_s3", "temp_dir", "redshift_iam_role"])
        self.conn = a["glue_connection_name"]
        self.src_database, self.src_table = a["src_database"], a["src_table"]
        self.landing = a["landing_table"]
        self.load_sql_s3 = a["load_sql_s3"]
        self.temp_dir, self.iam_role = a["temp_dir"], a["redshift_iam_role"]
        self.job_run_id = a["JOB_RUN_ID"]

    def read_load_sql(self):
        try:
            files = spark.sparkContext.wholeTextFiles(self.load_sql_s3).collect()
            assert len(files) == 1, f"expected one file at {self.load_sql_s3}, found {len(files)}"
            sql = files[0][1]
            assert "TRUNCATE" not in sql.upper(), "refusing a load script containing TRUNCATE (implicit commit)"
            return sql
        except Exception:
            print(traceback.format_exc())
            raise

    def read_source(self):
        try:
            return glueContext.create_dynamic_frame.from_catalog(database=self.src_database,
                                                                 table_name=self.src_table).toDF()
        except Exception:
            print(traceback.format_exc())
            raise

    def write_landing(self, df, post_sql):
        try:
            glueContext.write_dynamic_frame.from_options(
                frame=DynamicFrame.fromDF(df, glueContext, self.landing.split(".")[-1]),
                connection_type="redshift",
                connection_options={"useConnectionProperties": "true", "connectionName": self.conn,
                                    "dbtable": self.landing, "redshiftTmpDir": self.temp_dir,
                                    "aws_iam_role": self.iam_role,
                                    "preactions": f"DELETE FROM {self.landing};",
                                    "postactions": post_sql},
            )
        except Exception:
            print(traceback.format_exc())
            raise

    def main(self):
        try:
            sql = self.read_load_sql()
            df = self.read_source()
            logger.info("Read %s rows from %s.%s", df.count(), self.src_database, self.src_table)
            self.write_landing(df, sql)
            logger.info("Landed into %s and applied %s (run %s)", self.landing, self.load_sql_s3, self.job_run_id)
        except Exception:
            print(traceback.format_exc())
            raise


if __name__ == "__main__":
    try:
        job = LoadJob()
        job.set_arguments()
        job.main()
        logger.info("Script executed successfully")
    except Exception:
        print(traceback.format_exc())
        sys.exit(1)
