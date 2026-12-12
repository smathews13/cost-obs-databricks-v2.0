"""Tests run like Databricks Apps: forwarded identity headers are trusted."""
import os

os.environ.setdefault("COST_OBS_TRUST_FORWARDED_IDENTITY", "1")
