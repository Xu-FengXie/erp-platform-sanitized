import unittest

from app.drawing_groups import drawing_group


class DrawingGroupTests(unittest.TestCase):
    def test_bound_material_takes_priority_over_drawing_prefix(self):
        self.assertEqual(drawing_group("DEMO-MECH-001", "1.DEMO.O.1.001"), ("光学", ""))
        self.assertEqual(drawing_group("DEMO-OPT-001", "1.DEMO.E.1.001"), ("电气", ""))
        self.assertEqual(drawing_group("DEMO-MECH-001", ""), ("待归类", ""))
        self.assertEqual(drawing_group("DEMO-MECH-001", "1.DEMO.MX.001"), ("待归类", ""))

    def test_mechanical_keywords_and_legacy_numbers(self):
        for number, subgroup in (("demo_mech_001", "机加"), ("DEMO-SHEET-001", "钣金"), ("Demo-TEST-001", "测试"), ("OM-001", "其它"), ("I-L1-001", "其它"), ("DEMO-MECH-SHEET-001", "其它"), ("APPL-001", "其它")):
            with self.subTest(number=number):
                self.assertEqual(drawing_group(number, "1.DEMO.M.6.001"), ("机械", subgroup))
