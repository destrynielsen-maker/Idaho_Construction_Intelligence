from unittest import TestCase

from idaho_permits.jobsite_geography import resolve_jobsite_geography


MERIDIAN_GIS = {
    "state": "ID",
    "issuer": "Meridian",
    "source_name": "City of Meridian New Construction Permit GIS",
    "source_url": "https://gis.meridiancity.org/server/rest/services/CD/COMPASS_Tracking/FeatureServer/0/query",
    "record_kind": "building_permit",
    "permit_id": "R-NEW-2026-1078",
}
CANYON_TRACKER = {
    "state": "ID",
    "issuer": "Canyon County",
    "source_name": "Canyon County DSD Building Permit Tracker",
    "source_url": "https://maps.canyonco.org/arcgisserver/rest/services/DSD/Building_Permits_NEW_2023/FeatureServer/1/query",
    "record_kind": "building_permit",
    "permit_id": "BP2024-0022",
}
ADA_TRACKER = {
    "state": "ID",
    "issuer": "Ada County",
    "source_name": "Ada County building application tracker",
    "source_url": (
        "https://gisprodapi.adacounty.id.gov/arcgis/rest/services/"
        "DevelopmentServices/Planning_and_Building/MapServer/0/query"
    ),
    "record_kind": "building_permit",
}


class JobsiteGeographyTest(TestCase):
    def test_meridian_gis_uses_the_verified_municipal_scope(self):
        original = dict(MERIDIAN_GIS)
        self.assertEqual(resolve_jobsite_geography(MERIDIAN_GIS), {
            "county": "Ada",
            "city": "Meridian",
            "jobsite_area": "municipal",
            "geography_source_url": "https://about.meridiancity.org/community-development/building/",
        })
        self.assertEqual(MERIDIAN_GIS, original)

    def test_canyon_tracker_assigns_county_without_guessing_municipality_or_area(self):
        row = {**CANYON_TRACKER, "address": "100 Example Rd, Caldwell, Idaho"}
        location = resolve_jobsite_geography(row)
        self.assertEqual(location["county"], "Canyon")
        self.assertIsNone(location["city"])
        self.assertIsNone(location["jobsite_area"])
        self.assertTrue(location["geography_source_url"].endswith("/dsd-gis/"))

    def test_ada_tracker_establishes_unincorporated_area_without_a_city_filter_value(self):
        row = {**ADA_TRACKER, "address": "100 Example Rd, Boise, Idaho"}
        location = resolve_jobsite_geography(row)
        self.assertEqual(location["county"], "Ada")
        self.assertIsNone(location["city"])
        self.assertEqual(location["jobsite_area"], "unincorporated")

    def test_jefferson_county_report_has_a_mixed_service_area(self):
        row = {
            "state": "ID",
            "issuer": "Jefferson County",
            "source_name": "Jefferson County monthly building application report",
            "source_url": (
                "https://www.jcgov.us/DocumentCenter/View/7068/"
                "11-November-2026-Monthly-Building-Statistic-Report#page=1"
            ),
            "record_kind": "building_permit",
        }
        location = resolve_jobsite_geography(row)
        self.assertEqual((location["county"], location["city"], location["jobsite_area"]), ("Jefferson", None, None))

    def test_explicit_jobsite_facts_survive_a_conflicting_source_scope(self):
        row = {**MERIDIAN_GIS, "county": "  Canyon County  ", "city": "Nampa", "jobsite_area": "municipal"}
        location = resolve_jobsite_geography(row)
        self.assertEqual((location["county"], location["city"], location["jobsite_area"]), ("Canyon", "Nampa", "municipal"))
        self.assertIsNone(location["geography_source_url"])

    def test_restricts_scope_to_authorized_source_identity_and_record_kind(self):
        for replacement in (
            {"record_kind": "planning"},
            {"issuer": "Ada County"},
            {"state": "WA"},
            {"source_name": "Other City of Meridian permit source"},
            {"source_url": MERIDIAN_GIS["source_url"].replace("/FeatureServer/0/", "/FeatureServer/1/")},
            {"source_url": MERIDIAN_GIS["source_url"].replace("gis.meridiancity.org", "gis.meridiancity.org.example.com")},
            {"source_url": MERIDIAN_GIS["source_url"].replace("gis.meridiancity.org", "example.com@gis.meridiancity.org")},
            {"source_url": None},
        ):
            with self.subTest(replacement=replacement):
                result = resolve_jobsite_geography({**MERIDIAN_GIS, **replacement})
                self.assertTrue(all(value is None for value in result.values()))
