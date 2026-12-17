# Databricks notebook source
# MAGIC %md
# MAGIC # 06 — Retire v1: remove plaintext credentials
# MAGIC
# MAGIC Run only after v2 is accepted and v1 will not be used for rollback.
# MAGIC Rewrites v1 Delta rows without credentials, verifies none remain, vacuums,
# MAGIC records a report in Lakebase `setup_state` (`retire_v1_secrets`) and returns it.
# MAGIC
# MAGIC **Idempotent** — a rerun finds nothing to rewrite and vacuums again.

# COMMAND ----------

import json
import os
import sys

sys.path.insert(0, "/Workspace" + os.path.dirname(dbutils.notebook.entry_point.getDbutils().notebook().getContext().notebookPath().get()).replace("/notebooks", "/python"))

from retire_v1_secrets import scrub
from shared_setup_lib import _mark_step_done, pg_conn

# COMMAND ----------

for _k in ["ENDPOINT_NAME", "COST_OBS_CATALOG", "COST_OBS_SCHEMA"]:
    try:
        _v = dbutils.widgets.get(_k)
        if _v:
            os.environ[_k] = _v
    except Exception:
        pass

# COMMAND ----------

report = scrub(spark, os.environ["COST_OBS_CATALOG"], os.environ["COST_OBS_SCHEMA"])
with pg_conn() as conn:
    _mark_step_done(conn, "retire_v1_secrets", report)
print(json.dumps(report, indent=2))
dbutils.notebook.exit(json.dumps(report))
