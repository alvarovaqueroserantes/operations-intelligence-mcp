# Daily operations brief: orders, inventory and 3PL

An Operations Specialist can use `compile_daily_operations_brief` to prepare their daily follow-up from **three authorized private files**, without the tool writing to ERP, WMS, TMS or quality systems. The result is not meant to replace their judgment: it sets out what to ask, whom to ask and which source row it comes from.

| File | Core fields | Date check |
|---|---|---|
| Purchase orders | `purchase_order_id`, `item_id`/SKU, `promised_date`, `status` | The promised date is a commitment, not a physical ETA. |
| Inventory | `item_id`, `current_stock`, `daily_demand`, `snapshot_date` | The snapshot must be from the analysis date or the day before. |
| 3PL service | `on_time`, `in_full`, `expected_quantity`, `counted_quantity`, `severity`, `event_date` | Events from the last 30 days; OTIF states the denominator. |

Column names can be proposed automatically; the user confirms the mapping before interpreting the brief. All three files must belong to the same company workspace. If they come from different sessions, the brief requires verifying that their periods are comparable. Rows typed into a conversation are considered unverified even if their calculations are correct.

## How to use it

1. In Claude Code, import the files from an authorized folder; in remote Claude, upload CSV/XLSX files to the private upload channel and use the dataset identifiers you receive. A regular Claude attachment is not automatically sent to the MCP.
2. Review the proposed mappings and confirm them with `confirm_workspace_mapping` for each dataset.
3. Give `compile_daily_operations_brief` the three identifiers and an ISO `as_of` date (`YYYY-MM-DD`).
4. Read the gaps first and then the action queue. Each exception keeps the reference to the original row/sheet. Validate dates, units, usable stock and quality restrictions before calling or escalating.

The brief combines the PO/stock scenario, including the possible shortfall before the first promised receipt, with the 3PL's OTIF, inventory accuracy and incidents. It ranks serious incidents and critical/high-priority SKUs first. The 3PL targets are **pilot thresholds**, not a contractual SLA. A sample of fewer than ten eligible orders, missing dates, incomplete data or unconfirmed mappings produce `Needs Evidence`.

Synthetic example: a PO promises receipt of SKU A in seven days; 10 units remain and the average demand provided is 3 units/day. The scenario shows a shortfall of 11 units before that date, **assuming no other receipt arrives**. The next action is not to issue a purchase order: it is to confirm available stock, a physical ETA and the recovery plan. If 9 out of 10 3PL orders are OTIF, the 90% appears alongside the denominator and an investigation is opened, not an automatic assignment of blame.

## Security and limitations

- Local session files are tied to the person who imported them; another user from the same company cannot list, read, remap or include them in a brief. A dataset explicitly saved for the company can be shared within that workspace; modifying its mapping requires administration permissions.
- Old session manifests without a creator identifier are denied: they must be reimported. This decision avoids retroactively assuming ownership that was never recorded.
- Private data does not become evidence in the public graph. The brief only returns recommendations for human review; it does not release product, adjust stock or approve orders.
- The privacy control does not replace corporate policies on which files may be uploaded or retained. The current remote upload is ephemeral and does not constitute an encrypted corporate data store.

A job candidate can describe it like this, without claiming that a company already uses it: “I've built a prototype that cross-references my orders, stock and the operator's service so I can walk into the daily meeting with a prioritized list and the rows that justify each question. If the data doesn't add up, it tells me before suggesting an action”.
