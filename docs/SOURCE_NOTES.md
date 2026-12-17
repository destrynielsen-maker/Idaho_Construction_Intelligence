# Idaho source notes

## Bonneville County Planning and Zoning hearings

Bonneville County links its [public hearings app](https://www.bonnevillecountyidaho.gov/public-hearings) from the County department. Permit Progress records the exact case IDs for preliminary plats and rezonings on dated Planning and Zoning agenda tabs. The app rotates its current notices. Several views can describe the same case and agenda date, so the cleaner official case view supplies the evidence for one observation. The County's [December 2 Ellis Acres case](https://experience.arcgis.com/experience/9934db3a91a440769439fd1053046d4a/?views=PLT26-1985%3A-Ellis-Acres-Subdivision-pg-1-of-2) is the initial control, alongside two rezones. The December 9 agenda was reviewed and supplied no eligible preliminary plat or rezone. The County hearing page is the place to check for the next edition. These titles and hearing dates convey published agenda listings. County-issued building permits require a separate source.

## Caldwell City reviewed building permits

Caldwell’s [Building Safety report index](https://www.cityofcaldwell.org/Departments/Community-Development/Building-Safety-Division/Building-Bulletins-Reports) lists the City’s monthly building reports. Six issued detached-home rows were visually verified on [page 16 of the November 2026 report](https://www.cityofcaldwell.org/files/assets/city/v/1/building/documents/permit-apps/november-2026-building-report.pdf#page=16). The reviewed records include permit BR26-001382 issued November 2 at 4417 Tropic Way. The latest reviewed issue is November 4. The 18-page report’s 75 residential new-construction entries include townhouse and firewall work. The snapshot covers six selected rows only and reports no complete coverage interval or automated refresh. The six records carry the organization named in the report’s Contractor column and its exact page citation. The published names exclude personal and license-number suffixes.

The report names the City as the issuing authority. Caldwell’s incorporated geography matches Canyon County in both the [Census county-place crosswalk](https://www2.census.gov/geo/docs/reference/codes2020/place/st16_id_place2020.txt) and the [Idaho Transportation Department city boundaries](https://gisp.itd.idaho.gov/server/rest/services/GDWarehouse/PoliticalBoundaries/FeatureServer/1). The City’s source is distinct from Caldwell COMPASS development-review records. Routine publication reuses the reviewed archive and keeps its fixed review date. The next steps are to review the rest of November and check the City index for the December edition. A native City export with original issue dates would support broader recurring collection. Hosted jobs use the stored facts and the City’s report host remains on its access hold.

To verify the reviewed report file offline, set the Python module path to src and run
`python scripts/verify-caldwell-reviewed-source.py /path/to/november-2026-building-report.pdf`.
Pass `--index-html /path/to/building-reports.html` when an authorized copy of the City index is available. The script checks the original’s size and SHA-256 and can confirm its exact report link in saved index HTML.

## Automated sources
- Boise Development Tracker: official City of Boise `Development_Tracker_Open_Data` FeatureServer. Updated daily and treated as an **early-lead planning source**, not an issued-building-permit source. Records retain Boise's stable record ID, project name, planning status, address, planning type, description, area and direct Accela link when available. These records are stored with `stage=PLANNING` so downstream users can distinguish pre-permit opportunities from issued permits.
- Eagle: official City of Eagle iWorQ public permit portal. The live collector reads the current permit listing, keeps only `Building Residential` / `Building Commercial` records, and checks permit-detail scope before the shared classifier can promote a record as new construction. Trade permits remain excluded. Eagle's Laserfiche weekly reports remain the official historical/backfill path.
- Coeur d'Alene: official 45-day date-range `IssuedPermits` form (POST) PDF; structured parser extracts permit number, owner, address, project, issued date, valuation, type, contractor and architect/draftsman when present. An HTTP 5xx or non-PDF response is a source error, not a zero-permit report. On November 26, 2026 the public 45-day form returned HTTP 500 after a successful run on the same window; shorter date ranges and the City-linked weekly report also returned HTTP 500. Keep the last good history and do not substitute another jurisdiction or infer issuance from planning records.
- Meridian: official Construction Reports page; discovers current report PDFs and conservatively extracts only explicit new-build records with recognizable permit/date/address context.
- Nampa: official Permit Reports page; discovers weekly Permit Activity Type PDFs and uses the same conservative extraction rule.
- Kootenai County: official weekly building permit archive and report PDFs.
- Ketchum: the City publishes cumulative [Construction Activity Reports](https://ketchumidaho.gov/225/Construction-Activity-Report). Permit Progress retains the `Date Application Complete`, site, and explicit residential or multifamily new-construction type as printed. Issuance, inspection dates, and current stage remain unknown. For the November 2026 edition, the accepted annual scope is January–November. The November section contains one conflicting date for `26-KET-00399`, which is held for review. The automated source uses the published crawl delay and verifies the report counts or construction-cost totals by month.

## Expansion queue
Canyon County is the next Treasure Valley target. Caldwell, Star, Middleton, Twin Falls and Pocatello remain in the public source directory for qualifying sources without verified unattended collection.

## Prospecting rules
Keep: new single-family, duplex/fourplex/townhome, multifamily/apartments, commercial new construction, shells, warehouse/industrial, hotel/hospitality, mixed-use.
Suppress: reroof, HVAC/mechanical replacement, plumbing/electrical, solar, signs, fences, pools, windows/doors, small remodels and tenant improvements.

The stable key is `ID:JURISDICTION:PERMIT_NUMBER`.

### Meridian-only validation lane

Meridian source discovery uses the City construction report index and attributable
City-hosted PDFs. The newest labeled issue date (not the run date) drives freshness;
weekly and monthly overlaps are deduplicated. Contractor is the City's field, not
independent GC verification. This lane deliberately does not change Eagle, Nampa,
Coeur d'Alene or the collect/publish workflow.

### Coeur d’Alene outage and recovery

A successful response with a PDF but no verifiable primary permit rows is an
unconfirmed source result, not an authoritative zero: no empty-report marker
has been validated. Retain last-good history and first-seen data during outages.
On recovery, validate all accepted issue dates against the requested window and
deduplicate by permit key. Recovery is fixture-tested, not live-confirmed.


### Kootenai County reviewed iMS issue dates

The County's public guest Permit Activity report verifies seven new detached homes
across three reviewed Date Issued searches on December 2, 14 and 15, 2026.
The reviewed intake records the original issue dates, row numbers, workbook
hashes and matched County case links. The workbook supplies the published issue
date and snapshot status. The linked case may also show a later milestone.
An existing-structure conversion and a re-roof remain outside the
primary building scope. The weekly County PDF source keeps its own freshness.
The six reviewed records appear in Permit Progress and its exports.
[County jurisdiction](https://www.kcgov.us/220/Building) ·
[Public iMS reports](https://ims.kcgov.us/ims/Reports?cat=Permits)

### Kootenai County daily iMS register

Each normal refresh searches the County's current Pacific date and two prior
calendar days. The guest Permit Activity export uses Date Issued, Residential
Building and Commercial Building. Both dependent filters must finish loading
with Any selected. The native Excel report supplies issue dates, work, jobsite,
the printed total and type and subtype counts. Individual day searches supply
the case links only. A missing link for a qualifying row, a restricted response
or an unreconciled report fails the batch and keeps prior records available.

Permit Progress includes explicitly new detached houses and selected new
commercial structures with documented office, warehouse, retail or new
storage building scope. A search returning one case can open its detail page.
The page must match the issued date. When the visible list omits a qualifying
case, the public Permit Number search can resolve up to five missing links.
Finaled agricultural exemptions and building exterior work count only toward
report reconciliation when the original Issued column is dated.
This window can miss corrections outside three days. The weekly PDF and
reviewed editions retain their own history and separate source-health rows.
This collector adds no opportunity or RSS entries.

### Kootenai County reviewed historical windows

The six November 26 through December 13, 2026 reports contain 60 issued
building rows. The review adds 12 detached homes and three commercial
storage buildings. Two December 2 homes retain the earlier review. An as-built
unit and a canopy remain outside the primary-building scope. Each storage
building has its own permit and official case link. COM26-0092 carries the
reported area and conflicting printed dimensions as separate evidence.
The reviewed history has its own manual source-health entry.

### Nampa reviewed residential history

The November 9–15 and November 16–22 Civic Access issue-date searches returned
25 and 7 entries. The reviewed snapshot reconciles all 32 exact official case
details for issued new detached homes.
Permit Progress and the bounded issued-building readers carry these archived
records, exact case links and the portal's registered contractor company.
Search by issue date through the [City's Civic Access portal link](https://www.cityofnampa.us/1508/Online-Permits).
The weekly residential fallback reports its own freshness and coverage. An explicit,
reconciled empty response advances only the searched new-dwelling window. An empty result
that conflicts with an existing same-class official issue fails the collection. Provider
errors, access restrictions, and unverifiable results retain the previous successful window.
The separately reviewed City detail for RES-18865-2026 supplies its valuation,
parcel and documented applicant and owner. These details apply to its exact
issued case and jobsite. The registered contractor remains unverified.

The reviewed commercial cases include the permit-reported scope of work and new building
area. Nova Auto Group's permit links to the same-site City design review by exact address
and parcel. Open the City Plan case's Attachments tab for the April 29 decision letter
and the A1.0 plans and elevations. The A1.0 title block says 2409 Sundance Rd.
The City Plan Locations tab and the issued permit both list 2450 W Karcher Rd.
The November 18 building issue date comes from the building permit.
The December 7 Vintage Rose Event Center and Intermountain Gas Building cases
include City-reported valuation, jobsite, new building area, and the registered
contractor organization. Their City case records also identify the documented
applicant, designer and ownership roles. The Intermountain Gas detail links its
separate foundation-only sub-record issued November 5. The facts enrich two
previously published issues. The recurring two-class acquisition scope stays the
same.

### Eagle and Nampa collector scope
- Eagle: ingest new identities only from the official iWorQ listing/detail path and only with an explicitly labeled issue date, never a generic listing or application date. Keep existing Eagle rows in their existing history and publication paths even if a new detail response disagrees. Any correction/removal of historical leads is separate. An unavailable portal is not evidence of zero permits.
- Nampa: use City Permit Activity Type PDFs with matching issue-report periods and in-period dates. A City-linked fallback can still be stale. Contractor organization requires a single explicit registered-building-contractor/Associated Company pairing, not the applicant or owner or independent GC verification. Permit history and first-seen timestamps are retained.

Idaho Falls uses the city's public Cityworks GIS layer for a rolling 30-day window of issued residential and commercial new-construction permits. Dates come from the explicit issue timestamp in Mountain time, and each record links to its official case. Residential records without a verified housing subtype appear in Permit Progress. Source coverage follows the city issuing authority.
### Post Falls monthly issued building reports

The [City building department](https://postfalls.gov/175/Building) posts the latest monthly OpenGov report. Its residential and commercial new-construction tables link to permit-level public exports through **Details → Export CSV → Records**. The collector uses the latest two completed months present in the edition and reconciles every exported row in those months against the edition’s printed building-type totals. The prior edition can point to the same live export, so the edition counts set the verified window.

The November 2026 edition reconciles 62 October and November rows, including 58 primary residential, multifamily, and commercial buildings. The latest primary issue date is November 25. Use the official record ID, issue date, work type, building type, and address to match an exported record. The City records some multifamily work under the commercial permit record type. City-reported contractor names carry that label, and inspection, supplying-dealer, and procurement details remain unknown. The rolling City GIS and the monthly exports remain independently reported under the same permit-issuing authority. Existing keys and issue evidence stay intact when the sources overlap or the new source fails.

### Bonner County reviewed planning case

The fixed manual review covers Golden Tee Estates 11th Addition, Lot 2 (S0002-26). The August 27 hearing examiner approval is documented in the September 1 signed letter. The Board continued the appeal on November 17 and voted 3–0 on December 3 to uphold the preliminary plat approval with a water and sewer capacity calculation condition. The Board's motion identifies 22 residential lots, and the staff report and plat identify one additional open-space lot. The applicant, landowner, and project representative roles have source-specific evidence in the planning exports. Final plat recording and building issuance remain unverified. [County case dossier](https://www.bonnercountyid.gov/departments/Planning/s0002-26) · [County decision minutes](https://www.bonnercountyid.gov/meetingfiles/102115/minutes/6ac6951bbfe5432ea90d58a79d14a635.pdf#page=8)

## Valley County planning agendas

The [Planning and Zoning Commission calendar](https://www.valleycountyid.gov/departments/planningzoning/calendar/75/) lists County meeting IDs, dates, and published agenda PDFs. Permit Progress follows explicitly numbered land-use cases listed in the agendas for the preceding 90 days. A case can appear on several dates. The planning JSON and CSV retain each dated agenda citation, page, and document fingerprint, including revised documents. The published date shown for a case is its latest listed meeting date.

The December 10 agenda lists `CUP 21-27` and `PUD 98-01`. Their linked County documents also use `CUP 21-027` and `PUD 98-1` respectively. The same legacy case keeps its two-digit agenda number across these variations. Current case controls such as `SUB 26-013` retain the three-digit agenda format.

The exact `PUD 26-001` Red Ridge Village case includes reviewed public firm roles and concept documents in the permit drawer and planning exports. The November 19 minutes record the vote to table the case, and December 10 is a subsequent agenda listing. The reviewed fields describe the applicant's proposal and retain their own evidence alongside the agency's agenda observations. [County case dossier](https://www.valleycountyid.gov/departments/PlanningZoning/RedRidgeVillage)

The published calendars, meeting agendas, and decisions cover different evidence. This collector reports scheduled agenda listings, including amendments, extensions, and preliminary plans. It does not infer applications received, commission or board decisions, construction starts, or issuance. County planning cases and City of McCall permitting remain distinct. Missing agenda documents surface as partial coverage, and historical evidence survives a failed or shorter calendar pull.

### Bannock County-issued detached homes in Arimo

The County's monthly register publishes Arimo jobsites under the `City of Arimo` building permit type. The December 17, 2024 [County board decision](https://www.bannockcounty.gov/wp-content/uploads/2024/12/20241217-Minutes-Final.pdf#page=2) approved the [agreement](https://www.bannockcounty.gov/wp-content/uploads/2024/12/20241217-BOCC-Business-Meeting-Information-Packet.pdf#page=44), which assigns building permit issuance to Bannock County and renews annually unless terminated. The source preserves Bannock County as issuer and Arimo as jobsite city for the exact matching `A-` permit series when the report explicitly identifies a new detached dwelling. The [September report](https://www.bannockcounty.gov/wp-content/uploads/2026/11/SEPTEMBER-2026-MONTHLY-BUILDING-PERMIT-REPORT.pdf#page=1) lists `A-26-1` issued September 10. The [October report](https://www.bannockcounty.gov/wp-content/uploads/2026/11/OCTOBER-2026-MONTHLY-BUILDING-PERMIT-REPORT.pdf#page=1) lists `A-26-2` issued October 6. The source health export distinguishes the latest reviewed complete month, the latest explicit issue date and the next [monthly edition](https://www.bannockcounty.gov/planning/).

### Caldwell November 2026 reviewed scope

The saved City report has 691 row positions across 42 reconciled sections. The
New Residential section on pages 16–18 reconciles 75 individual rows, 75 reported
units, 189,759 square feet and $18,196,532.68 in reported valuation. The loader
keeps the six original permits and adds 54 detached homes and six townhomes, with
the latest reviewed new-building issue dated November 30. Nine townhome rows
with plan, firewall or administrative revisions stay withheld. The separate
Structure Type column controls attached and detached use even when a townhome
description says NEW SFD.

The 24 other building-work records cover additions, alterations, accessory work,
repairs, tenant improvements and two utility pump houses. They retain issue dates,
page evidence and the printed work classes. The printed count column on those
rows can count fixtures instead of dwellings. Construction units stay unknown.
Twenty-two of these rows and all 60 new-building additions have an unambiguous
contractor organization in the cited City column.

The 90 accepted building records appear in Permit Progress and the Scout issued
exports. The 60 detached homes qualify for existing opportunity and RSS rules.
Townhomes, secondary building work, other trades, fire and administrative rows
stay outside those new-building feeds. November remains a partial reviewed
edition, and scheduled runs replay the reviewed files offline.

## Caldwell reviewed City building reports

Check the [City building reports index](https://www.cityofcaldwell.org/Departments/Community-Development/Building-Safety-Division/Building-Bulletins-Reports) for the December 2026 edition when posted and for earlier City reports. Caldwell is partial manual coverage. Scheduled runs replay accepted editions from the checkout without fetching reports. The reviewed archive covers partial July through November 2026 editions.
The July New Residential section reconciles 136 rows across six panels. It supplies
126 issued permits and 126 reported dwellings. Ten July rows remain held, including
the two Approved rows with a date printed in the issue column. Compare that printed
date with the source status before establishing an issue date.
The August New Residential section reconciles 155 report rows across six panels. It supplies
151 issued permits and 151 reported dwelling units, with four held rows. The September section
reconciles 85 report rows and supplies 75 issued permits and 76 reported dwelling units, with
ten held rows. Each edition carries its own withheld dispositions.

For an additional month, review the official PDF offline and create a `data/caldwell-reviewed-editions/YYYY-MM.json` manifest using the October manifest as an example. Record the exact public PDF URL, SHA-256, page count and time reviewed. Transcribe each row in a selected section with the printed permit ID, issue date, status, jobsite, page and reported values. Reconcile the printed totals for rows, units, area, valuation and fees. Give unresolved rows a `withheld_reason`. Use the report wording and stated structure type to support building use and work scope. The intake supports residential new construction and the existing secondary work classes. Additional reviewed edition records appear in Permit Progress and the issued-building readers. Source-reported item quantities for secondary work stay in evidence fields.

For split-column editions, match each row across the identity and address, scope,
status, and issuance panels before transcribing it. The September manifest records exact
panel page numbers. When the issue column has a date on an Under Review row, record the
printed value separately from the official issue date and withhold the row.

Review the proposed IDs against the persisted ledger. Replay with the existing acceptance checks before release. Record which edition was newly obtained, which permits were backfilled, the latest verified official issue date, and any coverage still missing.

### Coeur d’Alene reviewed historical cases

A December 16, 2026 review matched 23 archived primary building permits to the City's
[public permit records](https://building.cdaid.org/Permits?permitNum=151974-B). The
selection spans July 30 to September 25. It covers 13 detached homes, five duplex
permits, three townhouse permits, one apartment building and one commercial shell.
Building counts and housing units cannot be inferred from the number of permits.

Only exact issuance dates from City case pages qualify. Contractor names require
the City's Contractor role and agreement with the report. Two cases have no confirmed
name. Trade permits, accessory projects and remodels are excluded. Nine IDs already
appeared among opportunities. The review adds building records without changing the
opportunity rules. Replaying this manifest does not extend automated source freshness.
