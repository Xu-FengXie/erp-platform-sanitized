import unittest

from scripts.refresh_procurement_progress import index_snapshot, resolve_progress


class ProcurementProgressRefreshTests(unittest.TestCase):
    def setUp(self):
        self.row = dict(pr="INQ01", code="M01", oa="OA01", project="P1", qty="1", unit="个")

    def resolve(self, *target):
        snapshot = {"custom": [], "standard": list(target), "archived": []}
        return resolve_progress(self.row, index_snapshot(snapshot))

    def test_material_match_does_not_require_quantity_or_unit(self):
        progress, _ = self.resolve({**self.row, "qty": "2", "unit": "PCS", "status": "未下单"})
        self.assertEqual(progress, "未下单")

    def test_oa_selects_matching_demand_and_conflicting_oa_is_not_matched(self):
        target = {**self.row, "status": "已到货"}
        other = {**target, "oa": "OA02", "status": "未下单"}
        self.assertEqual(self.resolve(target, other)[0], "已到货")
        self.assertEqual(self.resolve(other)[0], "")

    def test_conflicting_or_unmapped_progress_is_not_used(self):
        row = {**self.row, "status": "已到货"}
        self.assertEqual(self.resolve(row, {**row, "status": "未下单"})[0], "")
        self.assertEqual(self.resolve({**row, "status": "已提单"})[0], "")
        self.assertEqual(self.resolve({**row, "pr": "INQ02"})[0], "")
