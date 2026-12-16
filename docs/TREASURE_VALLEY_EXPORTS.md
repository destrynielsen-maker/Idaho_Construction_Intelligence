# Idaho permit data for Scout

The Idaho dashboard publishes the following files under its `data/` path. They describe public permit evidence. Scout matches them to its separately maintained private relationship register in the authorized environment.

| Dataset | JSON | CSV |
| --- | --- | --- |
| Building permits | `permit-progress.json`, where `permits[].record_kind` is `building_permit` | `permit-progress.csv` |
| Observed permit events | `permit-events.json`, `events` | `permit-events.csv` |
| Planning cases | `planning.json`, `planning` | `planning.csv` |
| Source health | `sources.json`, `source_health` | `source-health.csv` |

`permit-progress.json` keeps its existing mixed ledger for the dashboard. Its `record_kind` identifies each record. The building CSV contains building permits, and the planning exports contain planning cases. The existing `permits.json`, dashboard filters, download controls and RSS feeds continue to use their established paths. `sources.json` retains its collector status, source directory and `reporting_v1` metadata. `planning.json` and `permit-events.json` include `schema_version` and an ISO timestamp in `generated_at`.

For reviewed planning cases, `matched_case_evidence` contains documented firm roles, labeled official document links and the review date. The planning CSV stores this optional object as JSON. Use those sources with the agency's recorded planning status when reporting a proposed project.

## Choose the source for a building-permit question

- For all available building activity, including applications, issued permits, closures, earlier dates and multiple issuers, use [the progress ledger](https://destrynielsen-maker.github.io/Idaho_Construction_Intelligence/data/permit-progress.json) with `record_kind == "building_permit"` or [the building CSV](https://destrynielsen-maker.github.io/Idaho_Construction_Intelligence/data/permit-progress.csv). For issued counts, require `issued_flag == true` and an official `issue_date` in the requested inclusive range. Count by `key` and use `issuer` for issuing authority. Apply `city`, `county` or `jobsite_area` for site geography when supported.
- For a recent issued-only question within the published 90-day bounds, use the [bounded Scout issuer readers](https://destrynielsen-maker.github.io/Idaho_Construction_Intelligence/data/scout-index.html). Use their full JSON or CSV for work scope and address evidence. Use the compact Issue IDs readers to compare exact identities and dates. A window outside the bounded dates requires the complete ledger.
- For sales opportunities, use `permits.json` and the RSS feeds. They select leads and the RSS subscriptions cap their entries. The Verified Issued feed also applies the new-construction lead criteria. Use the building readers to include issued townhomes, additions, alterations and other work outside the opportunity selection.

Read [source health](https://destrynielsen-maker.github.io/Idaho_Construction_Intelligence/data/source-health.csv.html) before describing coverage. Caldwell is a partial, manually reviewed City permit source. Its building readers include the accepted townhome and other work permits. A routine publication can replay the same reviewed edition without retrieving any City report. Report the most recent verified official issue and any reviewed edition separately from the site publication time.

## Direct reader access

Open the [Scout issuer index](https://destrynielsen-maker.github.io/Idaho_Construction_Intelligence/data/scout-index.html) when a reader cannot retrieve the full exports. Each issuer has a smaller JSON and CSV with verified building issue dates from the most recent 90 days. Use the smaller JSON and CSV to perform the same date and identity checks as in the statewide files. The CSV reader link serves the same CSV text in static HTML, including for source health. The index and JSON show the generated snapshot and date limits. Use the Issue IDs links for exact set comparisons in readers that truncate the full issuer files. The compact JSON identifies the issuer and lists its CSV field order. Each row contains the official permit ID, record kind, and issue date.

The version 1 building CSV and bounded full Scout issuer files append the supported
jobsite address, units, valuation, county, city, jobsite area and their provenance.
Existing headers retain their order. The compact issue-ID files continue to expose
only stable permit ID, record kind and official issue date. The field evidence map
distinguishes source-reported evidence from an exact opportunity-key match.

## Records and event evidence

Join events to building permits using `permit_key` on an event and `key` on the permit. The existing key combines the state, issuing jurisdiction and official permit ID. Preserve it as published. `permit_id` is the original official identifier. Permit IDs on their own can recur across jurisdictions.

`stage` is the normalized stage. `source_status` retains the issuer's wording, `source_url` links to the supporting source, and `source_status_url` can identify a separate status record. `received_date`, `review_result`, `review_date`, `issued_flag`, `issue_date`, `closed_date` and `inspection_status` represent separate facts. `source_evidence` preserves supported publisher details such as Canyon County's original milestone fields and Nampa report PDF page and SHA-256 when available. `evidence_conflicts` lists discrepancies for review. A missing inspection value means inspection activity is unknown. Review approval and verified issuance have separate stage values.

The five original construction RSS feeds carry sales opportunities at multiple stages, including applications with building review approval. They keep their existing subscription URLs and permit GUIDs. The [Verified Issued Permits feed](https://destrynielsen-maker.github.io/Idaho_Construction_Intelligence/feeds/verified-issued.xml) includes qualifying new-construction leads with a building-permit record, a verified issued stage and an official issue date. Its latest 200 entries are ordered by official issue date.

The RSS item `pubDate` is its recorded first feed publication timestamp. For existing items that predate RSS publication tracking, the migration uses the first recorded observation where available. Subsequent refreshes preserve those timestamps. Item descriptions show the official milestone date separately when it is available.

For a count of permits issued during a date window, use `issue_date` with a verified issuance milestone in `permit-progress.csv` or the `building_permit` rows of `permit-progress.json`. Count a permit once by `key`. The legacy `issued_date` in `permits.json` can contain another source date, such as the date an application was received.

`project_name` and `named_parties` reflect available source evidence. Each named party has `name`, `role`, `source_url` and `source_role`. A named role is limited to what the cited permit source supports. Branch, supplier, purchaser, contact, rep and account relationships belong in the private register. Public permits do not establish them.

`first_observed_at` is the first recorded ledger observation when available. It may be null on historical records. `last_observed_at` records the latest successful observation of that record. An initial observation establishes a baseline. A source-reported milestone on a baseline row can support a historical activity date without implying that the system observed a transition.

Standalone events contain verified changes to existing building permits. Each has an `event_id`, permit identity, `field`, `previous_value`, `new_value`, `observed_at` and optional official `event_date`. `source_name`, `source_url`, `source_status` and `source_evidence` identify the supporting evidence. The compatibility JSON retains older embedded `changes`. Use the standalone events dataset for verified changes. The building CSV focuses on current facts and leaves change history in the events export.

## Dates and collection health

Official civil dates use `YYYY-MM-DD`. Observation and collection times use ISO timestamps with an offset. Use Mountain Time for the seven-day report window. Compare official event dates to that window and record its cutoff. A newly observed historical record can have an older official activity date. Where a verified change lacks an official date, report its observation time and mark the official date unknown.

Source health records identify `state`, `issuer`, `source_name` and `source_url`. `record_kind` identifies building or planning scope where configured. `status` can be `successful`, `partial`, `stale`, `failed`, `manual`, `lookup_only`, `unavailable` or `unknown`. `last_attempt_at` records collection attempt time, while `last_successful_refresh` records the last successful result for that source scope. `latest_official_record_date` identifies the most recent source-verified record date available. `coverage_start` and `coverage_end` are populated from an explicit publisher reporting period or query scope. An available record date does not establish complete coverage. `limitation` explains the source scope or latest problem when known.

`latest_qualifying_issued_permit_date` gives the newest verified issue date among the building records accepted from that exact issuing authority and source in Permit Progress. The latest official record date can describe a different milestone or report fact. The dashboard source cards show both fields for matched building sources. After a failed collection the issuance date still describes retained permits, and source health shows the failure and previous successful refresh. Sources without a matched issued building record have a blank issuance date.

Retained permit rows remain usable evidence after a failed refresh. A collection using an alternate route does not refresh the inactive source's status or coverage. Check each source's freshness and coverage before describing recent activity. Nampa's public fallback covers verified issued residential dwellings in its limited scope. Commercial leads require official case and work-scope evidence. Canyon's generic source status is displayed alongside its independently verified review and issuance facts.

## Run Scout's private branch brief

Download the public snapshots above to one directory. Run the brief from this checkout in the authorized environment. Give it a private register stored outside the checkout and the register's exact branch ID.

```text
python scripts/scout_branch_brief.py --public-data public/data --register path-to-private-register.json --branch-id exact-branch-id --as-of 2026-11-29T09:00:00-07:00
```

The register uses `branches` with `id` and `label` and `relationships` with `branch_id`, `company_id`, `company_name`, `evidence`, `verified_on`, and `source_identities`. Each source identity uses `issuer`, `role`, the exact public `name`, `evidence`, and `verified_on`. Verify the branch relationship and the company-to-permit identity separately. The brief writes only to standard output. Keep any saved brief and the register in authorized private storage. The fixture in the tests uses fictional entities.

The cutoff includes its Mountain calendar date and the previous six dates. Source-reported dates keep civil-day precision. Older discoveries and changes with an unknown official date are labeled separately. Conflicting source facts are excluded from source-reported activity, and verified event records retain their own contemporaneous evidence.

## CSV encoding

CSV files are UTF-8 and use header names that match the JSON fields. Blank CSV cells represent JSON `null`. Booleans are `true` or `false`. Arrays, evidence objects and the non-null event `previous_value` and `new_value` are JSON-encoded in their cells. Text that could be interpreted as a spreadsheet formula has a leading apostrophe for safe opening in spreadsheet applications. Use the JSON value as the exact source text when that distinction matters.
