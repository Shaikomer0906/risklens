import sys
from awsglue.transforms import *
from awsglue.utils import getResolvedOptions
from pyspark.context import SparkContext
from awsglue.context import GlueContext
from awsglue.job import Job
from awsglue.dynamicframe import DynamicFrame
from pyspark.sql import functions as F
from pyspark.sql.window import Window

args = getResolvedOptions(sys.argv, ['JOB_NAME'])
sc = SparkContext()
glueContext = GlueContext(sc)
spark = glueContext.spark_session
job = Job(glueContext)
job.init(args['JOB_NAME'], args)

# --- Read from Glue Data Catalog ---
transactions_dyf = glueContext.create_dynamic_frame.from_catalog(
    database="risklens_db",
    table_name="transactions"
)
accounts_dyf = glueContext.create_dynamic_frame.from_catalog(
    database="risklens_db",
    table_name="accounts"
)

transactions_df = transactions_dyf.toDF()
accounts_df = accounts_dyf.toDF()

# --- Clean ---
transactions_df = transactions_df.dropna(subset=["transaction_id", "account_id", "amount", "timestamp"])
transactions_df = transactions_df.withColumn("amount", F.col("amount").cast("double"))
transactions_df = transactions_df.withColumn("timestamp", F.to_timestamp("timestamp"))

# --- Enrich: join account profile ---
enriched_df = transactions_df.join(
    accounts_df.select("account_id", "home_city", "home_state", "typical_min_amount", "typical_max_amount"),
    on="account_id",
    how="left"
)

# --- Feature: transaction velocity in preceding 10-minute window ---
window_spec = Window.partitionBy("account_id").orderBy(F.col("timestamp").cast("long")).rangeBetween(-600, 0)
enriched_df = enriched_df.withColumn("txn_count_last_10min", F.count("transaction_id").over(window_spec))

# --- Feature: amount outside the account's typical range ---
enriched_df = enriched_df.withColumn(
    "amount_outside_typical_range",
    (F.col("amount") < F.col("typical_min_amount")) | (F.col("amount") > F.col("typical_max_amount"))
)

# --- Feature: transaction state differs from account's home state ---
enriched_df = enriched_df.withColumn(
    "location_mismatch",
    F.col("state") != F.col("home_state")
)

# --- Write to curated S3 as Parquet ---
enriched_dyf = DynamicFrame.fromDF(enriched_df, glueContext, "enriched_dyf")

glueContext.write_dynamic_frame.from_options(
    frame=enriched_dyf,
    connection_type="s3",
    connection_options={"path": "s3://risklens-curated-data-shaik-omer/transactions_enriched/"},
    format="parquet"
)

job.commit()
