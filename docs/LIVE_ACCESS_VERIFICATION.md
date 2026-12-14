# Live app access verification

Run on an isolated bundle deployment with two consenting, distinct Databricks
users. Use normal Databricks Apps sign-in for manual steps, or separate
workspace OAuth user profiles for API checks. Never share credentials or set
forwarded headers yourself. Use fixture rows with recognizable synthetic
identities and query text in one included and one excluded workspace.

1. As the administrator, confirm `/api/user/me` returns `admin`. Load a
   seven-day SQL report and confirm the included fixture is present. For this
   test only, leave the admin report masking toggles off to verify the two roles
   see different views of the same cached data.
2. Give the second user app `CAN_USE`, but no in-app role. As that user,
   confirm `/api/user/me` reports `restricted`, the dashboard displays the
   access notice, and GETs on `/api/billing/summary` and
   `/api/dbsql/top-queries` return 403 without results.
3. Assign that same user the in-app Consumer role. Check the same URLs and
   filters as the admin. Verify that included totals are visible, the excluded
   workspace stays excluded, and SQL text and identities are masked regardless
   of cache order. Verify that user drill-down, setup grants, and permission
   changes remain unavailable. A failed grant preflight on an unprivileged
   administrator must not change any catalog grants.
4. As the Consumer, manually export SQL and Users data to CSV and PDF. Check
   that the files contain the expected totals and masked values but no
   fixture identifiers, SQL text, or rows from the excluded workspace.
5. Remove the in-app Consumer role without changing `CAN_USE`. Repeat GETs
   without a hard refresh: they must return 403. The open dashboard should
   show the access notice on its next access check. Previously downloaded files
   are not revocable.
6. Separately verify [direct Gold access](GOLD_DATA_ACCESS.md). The Consumer
   should not have direct access unless independently authorized.

Record the candidate SHA, deployment or run link, date, and pass/fail for each
role, scope, and export format. Do not retain tokens, customer spend, raw
queries, or real user identifiers in the evidence. Local tests do not count as
this live check.
