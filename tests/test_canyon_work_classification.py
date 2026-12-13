"""Use the county's official retained and current descriptions as controls."""

import unittest

from idaho_permits.collectors.canyon_work import classify_canyon_work


class CanyonWorkClassificationTest(unittest.TestCase):
    def test_retained_county_controls_keep_use_and_work_independent(self):
        cases = [
            ('BP2023-0982', 'NEW SFR W/ ATTACHED GARAGE Final SWDH met in office 9/6/24 MG',
             'single_family', 'new_construction'),
            ('BP2023-0980', 'SFR ADDITION 1684 SQFT 1 kitchen, 1 living, 2 beds, 1 bath, 1 garage '
             'Final SWDH & Fire met in office 11/18/24 MG', 'single_family', 'addition'),
            ('BP2023-0981', '60X51 ENGINEERED SHOP', 'unknown', 'unspecified'),
        ]
        for permit_id, description, use, scope in cases:
            with self.subTest(permit_id=permit_id):
                self.assertEqual(classify_canyon_work(description), {
                    'building_subtype': use,
                    'work_scope': scope,
                })

    def test_current_county_controls_require_separate_evidence_for_new_scope(self):
        for description, scope in [('NEW SFR W/ ATTACHED GARAGE', 'new_construction'),
                                   ('SFR W/ ATTACHED GARAGE', 'unspecified')]:
            with self.subTest(description=description):
                self.assertEqual(
                    classify_canyon_work(description, 'Residential', '101 Single Family Residence'),
                    {'building_subtype': 'single_family', 'work_scope': scope},
                )

    def test_source_classifications_do_not_resolve_contradictions_or_ambiguous_work(self):
        cases = [
            ('SFR W/ ATTACHED GARAGE', 'Commercial', '101 Single Family Residence', 'unknown', 'unspecified'),
            ('', 'Residential', '437 Additions, Alterations, Conversions - NonResidential', 'unknown', 'unspecified'),
            ('', 'Residential', '434 Additions, Alterations, Conversions - Residential',
             'residential_unspecified', 'unspecified'),
            ('NEW SFR', 'Residential', '434 Additions, Alterations, Conversions - Residential',
             'single_family', 'unspecified'),
            ('SHOP', 'Commercial', '316 Commercial Shop', 'commercial', 'unspecified'),
            ('SHOP', 'Residential', '328 Sheds, Barns, Storage', 'residential_unspecified', 'unspecified'),
            ('', 'Residential', '433 Accessory To Residence', 'accessory_other', 'accessory_structure'),
        ]
        for description, subtype, classification, use, scope in cases:
            with self.subTest(description=description, classification=classification):
                self.assertEqual(classify_canyon_work(description, subtype, classification), {
                    'building_subtype': use,
                    'work_scope': scope,
                })

    def test_manufactured_and_secondary_dwellings_do_not_establish_primary_new_construction(self):
        cases = [
            ('BP2026-0898', 'Manufactured home only on standard foundation.',
             'Manufactured Home', '106 Manufactured Home - New', 'residential_unspecified'),
            ('BP2026-0833', 'REPLACEMENT RESIDENCE - DW MFH ON PERMANENT FOUNDATION',
             'Manufactured Home', '106 Manufactured Home - New', 'residential_unspecified'),
            ('BP2026-0919', 'SECONDARY RESIDENCE / 2026 DW MFH',
             'Residential', '214 Guest House', 'accessory_other'),
            ('BP2026-0907', 'GUEST HOUSE/SECONDARY RESIDENCE 1 bedroom, 1 & 1/2 bath',
             'Residential', '214 Guest House', 'accessory_other'),
            ('synthetic conflict', 'NEW SFR', 'Residential', '214 Guest House', 'unknown'),
            ('synthetic move-on', 'NEW SFR', 'Residential', '102 Move on Residence', 'single_family'),
        ]
        for permit_id, description, subtype, classification, use in cases:
            with self.subTest(permit_id=permit_id):
                self.assertEqual(classify_canyon_work(description, subtype, classification), {
                    'building_subtype': use,
                    'work_scope': 'unspecified',
                })

    def test_explicit_scope_does_not_promote_trade_or_residential_unspecified_to_new_homes(self):
        cases = [
            ('New residential', 'residential_unspecified', 'new_construction'),
            ('NEW SFR ADDITION', 'single_family', 'addition'),
            ('Commercial tenant improvement', 'commercial', 'tenant_improvement'),
            ('New residential plumbing', 'residential_unspecified', 'trade_work'),
            ('Residential alteration', 'residential_unspecified', 'remodel_alteration'),
            ('Demolition of a single-family residence', 'single_family', 'demolition'),
        ]
        for description, use, scope in cases:
            with self.subTest(description=description):
                self.assertEqual(classify_canyon_work(description), {
                    'building_subtype': use,
                    'work_scope': scope,
                })


if __name__ == '__main__':
    unittest.main()
