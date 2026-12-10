"""Skeleton for a Spark Glue job that reads a source table and writes a Redshift target.

Copy, rename, and fill in `transform_df`. Job arguments (set via job-parameters JSON):
  --glue_connection_name  Glue connection to Redshift (carries URL and credentials)
  --dbt_name              target table, schema-qualified (schema.table)
  --src_dbt_name          source table, schema-qualified
  --temp_dir              s3:// staging prefix for the Redshift COPY
  --redshift_iam_role     role Redshift assumes to read temp_dir
  --key_column            surrogate key column on the target
  --order_column          column that orders new rows when keys are assigned
JOB_RUN_ID is auto-populated by Glue and does not need requesting.

Conventions this skeleton bakes in:
  - Logs go to stdout; Glue ships them to CloudWatch Logs.
  - Every method re-raises; the entry point prints the traceback and sys.exit(1), which is what
    marks a Glue run FAILED. A swallowed exception reports SUCCEEDED.
  - The preaction is DELETE, not TRUNCATE: Redshift TRUNCATE commits implicitly, so a failed COPY
    would leave the table empty. DELETE rolls back with the COPY. Never pass an empty preaction;
    use "select 1;" for a true append.
  - Redshift does not enforce PRIMARY KEY/UNIQUE; key uniqueness is the job's responsibility.
"""
import sys
import traceback
import logging

from awsglue.context import GlueContext
from awsglue.dynamicframe import DynamicFrame
from awsglue.utils import getResolvedOptions
from pyspark.context import SparkContext
from pyspark.sql import Window
from pyspark.sql.functions import col, current_timestamp, lit, row_number
from pyspark.sql.types import LongType

logger = logging.getLogger("Glue_log")
logger.setLevel(logging.INFO)
stream = logging.StreamHandler(sys.stdout)
stream.setLevel(logging.DEBUG)
logger.addHandler(stream)

sc = SparkContext.getOrCreate()
glueContext = GlueContext(sc)
spark = glueContext.spark_session

KEY_SEED = 1000000000


class transform:

    def set_arguments(self):
        a = getResolvedOptions(sys.argv, ["glue_connection_name", "dbt_name", "src_dbt_name", "temp_dir",
                                          "redshift_iam_role", "key_column", "order_column"])
        self.conn = a["glue_connection_name"]
        self.dbt_name = a["dbt_name"]
        self.src_dbt_name = a["src_dbt_name"]
        self.temp_dir = a["temp_dir"]
        self.iam_role = a["redshift_iam_role"]
        self.key_column = a["key_column"]
        self.order_column = a["order_column"]
        self.job_run_id = a["JOB_RUN_ID"]

    def read_query(self, query):
        try:
            return glueContext.create_dynamic_frame.from_options(
                connection_type="redshift",
                connection_options={"useConnectionProperties": "true", "connectionName": self.conn,
                                    "sampleQuery": query, "redshiftTmpDir": self.temp_dir,
                                    "aws_iam_role": self.iam_role},
            ).toDF()
        except Exception:
            print(traceback.format_exc())
            raise

    def write_table(self, df, pre_sql_query):
        try:
            assert pre_sql_query.strip(), "preaction must be non-empty; use 'select 1;' for append"
            glueContext.write_dynamic_frame.from_options(
                frame=DynamicFrame.fromDF(df, glueContext, self.dbt_name.split(".")[-1]),
                connection_type="redshift",
                connection_options={"useConnectionProperties": "true", "connectionName": self.conn,
                                    "dbtable": self.dbt_name, "redshiftTmpDir": self.temp_dir,
                                    "aws_iam_role": self.iam_role, "preactions": pre_sql_query},
            )
        except Exception:
            print(traceback.format_exc())
            raise

    def assign_surrogate_key(self, df, max_key):
        # MAX() over an empty table returns one NULL row, not zero rows: guard the value.
        if max_key is None:
            max_key = KEY_SEED
            logger.info("Target empty, seeding surrogate key from %s", max_key)
        # Unpartitioned window = one Spark partition; keep the batch bounded.
        w = Window.orderBy(self.order_column)
        df = df.withColumn(self.key_column, (lit(max_key) + row_number().over(w)).cast(LongType()))
        return df.select(self.key_column, *[c for c in df.columns if c != self.key_column])

    def add_audit_columns(self, df):
        return (df.withColumn("crea_dt", current_timestamp())
                  .withColumn("crea_by_user_id", lit(self.job_run_id))
                  .withColumn("last_updt_dt", current_timestamp())
                  .withColumn("last_updt_by_user_id", lit(self.job_run_id)))

    def transform_df(self, df):
        # TODO: business logic
        return df

    def main_ingestion(self):
        try:
            src = self.read_query(f"SELECT * FROM {self.src_dbt_name}")
            logger.info("Read %s rows from %s", src.count(), self.src_dbt_name)
            df = self.transform_df(src)
            # Full reload, so the key restarts from the seed; for an append, read MAX(key) from the target.
            df = self.add_audit_columns(self.assign_surrogate_key(df, None))
            self.write_table(df, f"DELETE FROM {self.dbt_name};")
            logger.info("Wrote %s rows to %s", df.count(), self.dbt_name)
        except Exception:
            print(traceback.format_exc())
            raise


if __name__ == "__main__":
    try:
        t_obj = transform()
        t_obj.set_arguments()
        t_obj.main_ingestion()
        logger.info("Script executed successfully")
    except Exception:
        print(traceback.format_exc())
        sys.exit(1)
