# Published records, details and official evidence

The dashboard has two overlapping datasets. Permit progress includes the published
building-permit ledger and separate planning records. Construction opportunities
are the retained records that meet the existing sales qualification rules. Their
counts must not be added together or described as every permit issued in Idaho.

Each view reports its published count, matching count and visible row range. All
matching records are accessible through pagination and the filtered CSV includes
every match. The opportunity summary cards use those same filters. The startup
30-day/score-30 view is preserved, with a visible action to remove all filters,
including County and City. Recent windows use inclusive Mountain calendar days.
This reconciles the useful matching-summary work proposed in draft PR #44 with
the current geography controls and permit-progress ledger.

Each row has separate agency navigation and **View details** actions. Details use
the exact published key and expose the available public fields, source wording,
dates and original nested evidence. Where the same key occurs in both datasets,
both published records remain distinguishable. Missing information stays unknown.

Official links identify their destination: individual permit, individual machine
record, report, dataset, search or source portal. The Canyon County and Post Falls
layer links are scoped to the existing collector's exact recorded permit-number
field only when the stored raw ID agrees. Reports keep their supplied page anchors.
A shared report or changing report portal is not presented as an individual permit.
The UI does not bypass agency access restrictions or promise continued availability.

The shared detail renderer escapes content and suppresses credentialed, signed or
session-based navigation. It redacts such values from the expanded field display.
Source records themselves are unchanged.

Validation: `node --test tests/test_permit_progress_ui.cjs
tests/test_dashboard_records.cjs tests/test_permit_ui.cjs` and the existing Python
unittest suite. The actual published opportunity snapshot is traversed across all
pages, reconciled with CSV, and checked against every stable key. Source acquisition,
record qualification, historical ledgers, RSS identities and publication dates are
outside this presentation repair.
