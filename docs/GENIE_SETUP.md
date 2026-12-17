# Genie Dependencies

Genie has two separate v2 surfaces:

- **Genie cost tab:** static reporting from billing gold. It does not require a
  Genie space.
- **Ask Genie:** conversations against one curated Genie space. It requires the
  space and signed-in-user access.

## DAB setup

The supported deployment flow is [DEPLOYMENT_V2.1.md](DEPLOYMENT_V2.1.md).
Do not run a standalone import script or edit a local `.env` file for a
customer deployment.

- Leave `genie_space_id` empty to let `seed_genie` create/reuse the customer
  `cost-obs` space.
- Pass an existing space ID to reuse a customer-owned space.
- Setup stores the resolved ID in Lakebase and grants the app service principal
  `CAN_RUN` when the permissions API is available.
- Setup gives the `genie_viewer_group` bundle variable's group `CAN_RUN` on the
  space, because Ask Genie runs as the signed-in user. The default, `users`, is
  every workspace user; name a narrower group to limit Ask Genie, or `none` to
  skip the grant and manage the space's permissions yourself. Setup fails if
  the grant does not apply.

The space is not an Apps resource binding because an empty space ID is rejected
by the Apps API.

## Curated sources

The space is designed for:

- `system.billing.usage`
- `system.billing.list_prices`
- optional `system.billing.account_prices`
- `system.access.workspaces_latest`

It answers list-price account/workspace/product questions. Cloud invoice
actuals and per-query warehouse-cost detail are outside the curated contract.

## Identity

Ask Genie calls run as the signed-in user, not as the app service principal.
If the app has a configured workspace pool, Ask Genie is disabled: a Genie
query can run before the app can inspect it, and app-side filtering would not
enforce that pool. The Genie cost tab remains available and scoped.

The user therefore needs:

- permission to use the Genie space (`CAN_RUN`, from `genie_viewer_group`);
- permission to use its SQL warehouse;
- access to the curated Unity Catalog sources.

The app's `CAN_RUN` grant supports setup/status and compatibility operations; it
does not replace end-user access.

## Verification

1. Confirm `seed_genie` succeeded.
2. Open Ask Genie as a representative non-admin user.
3. Ask a supported question such as "What were the top workspaces by list-price
   spend last month?"
4. Confirm the answer identifies its period and price basis.
5. Confirm an unsupported cloud-invoice question is rejected or qualified.

If the static Genie cost tab fails, troubleshoot gold and billing grants. If
only Ask Genie fails, troubleshoot the space and signed-in-user permissions.
