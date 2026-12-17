# Databricks notebook source
# MAGIC %md
# MAGIC # 07 — Roll back a v1 to v2 cutover
# MAGIC
# MAGIC 1. Send users back to the v1 app (it was never modified by the migration).
# MAGIC 2. Run this job: it records the rollback in Lakebase `setup_state`
# MAGIC    (`rollback_to_v1`) and clears the v2 migration checkpoints, so the next
# MAGIC    `cost_obs_setup -t upgrade` run re-reads v1's current state.
# MAGIC
# MAGIC v2 data in Lakebase is kept for diagnosis; uninstall is a separate step.

# COMMAND ----------

import json
import os
import sys

sys.path.insert(0, "/Workspace" + os.path.dirname(dbutils.notebook.entry_point.getDbutils().notebook().getContext().notebookPath().get()).replace("/notebooks", "/python"))

from migrate_delta_to_lakebase import prepare_cutover_retry

# COMMAND ----------

for _k in ["ENDPOINT_NAME", "COST_OBS_CATALOG", "COST_OBS_SCHEMA", "ROLLBACK_REASON"]:
    try:
        _v = dbutils.widgets.get(_k)
        if _v:
            os.environ[_k] = _v
    except Exception:
        pass

# COMMAND ----------

record = prepare_cutover_retry(os.environ.get("ROLLBACK_REASON", ""))
print(json.dumps(record, indent=2, default=str))
dbutils.notebook.exit(json.dumps(record, default=str))
