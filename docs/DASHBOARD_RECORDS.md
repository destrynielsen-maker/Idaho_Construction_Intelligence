# Published records, details and official evidence

The dashboard has two overlapping datasets. Permit progress includes the published
building-permit ledger and separate planning records. Construction opportunities
are the retained records that meet the existing sales qualification rules. Their
counts must not be added together or described as every permit issued in Idaho.

Each view reports its published count, matching count and visible row range. All
matching records are accessible through pagination and the filtered CSV includes
every match. The startup Building permits view shows all dates. The separate Sales
opportunities view offers an optional score filter. Reset clears selection,
including County and City. Recent windows use inclusive Mountain calendar days.

The normalized building ledger and the display retain reported address, units and
valuation. A supported source fact takes precedence over an exact same-issuer
permit-key match from the published opportunities. The provenance of an enriched
field is available in the collected facts. Units belong to the individual permit.
Blank units are unknown. Explicit supported zero remains zero. Raw values retain
their source precision and displayed currency is rounded at the final sum.

Issuer and jobsite geography are distinct. The county and city selectors use
verified source scope or accepted jobsite values. County-only evidence can leave
municipality unknown. An unincorporated designation requires supported jurisdiction
scope and does not become a city option.

Canyon County building use and work scope are independent. The County tracker
supplies the description and, for current observations, its raw subtype and
classification. Use and scope derived from that evidence appear in the building
table, details, filtered CSV, and progress and Scout exports. Counts labeled by
building use include all work scopes. The work scope filter isolates supported
new construction, additions, and other explicitly identified work. Older
descriptions with no clear subtype or scope stay unknown or unspecified. The
county can close a permit administratively, and an official issuance date or
closed status does not verify inspection activity or project completion.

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
