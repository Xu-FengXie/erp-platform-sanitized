import unittest

from app.classification_policy import build_hierarchy_decision, classification_action
from app.models import MaterialCategory


def category(prefix, name, parent_prefix=None):
    return MaterialCategory(
        prefix=prefix,
        name=name,
        full_name=name,
        parent_prefix=parent_prefix,
        level=len(prefix.split(".")),
    )


class ClassificationPolicyTests(unittest.TestCase):
    def setUp(self):
        self.categories = [
            category("1", "原材料"),
            category("1.ELC", "电气类", "1"),
            category("1.MEC", "机械类", "1"),
            category("1.ELC.5", "传感器", "1.ELC"),
            category("1.MEC.6", "连接件", "1.MEC"),
        ]

    def test_hierarchy_stops_when_sibling_branches_are_too_close(self):
        candidates = [
            {"category": {"prefix": "1.ELC.5", "name": "传感器"}, "score": 92.0},
            {"category": {"prefix": "1.MEC.6", "name": "连接件"}, "score": 86.0},
        ]

        result = build_hierarchy_decision(candidates, self.categories)

        self.assertFalse(result["complete"])
        self.assertTrue(result["stopped"])
        self.assertEqual(result["stop_reason"], "同级候选接近")
        self.assertEqual(result["recommended_prefix"], "")

    def test_high_separation_builds_a_complete_terminal_path(self):
        candidates = [
            {"category": {"prefix": "1.ELC.5", "name": "传感器"}, "score": 122.0},
            {"category": {"prefix": "1.MEC.6", "name": "连接件"}, "score": 71.0},
        ]

        hierarchy = build_hierarchy_decision(candidates, self.categories)
        action = classification_action(
            {
                "score": 122.0,
                "gap": 51.0,
                "evidence_group_count": 3,
                "level": "高",
                "percent": 96,
            },
            hierarchy,
            conflicts=[],
        )

        self.assertTrue(hierarchy["complete"])
        self.assertEqual(hierarchy["recommended_prefix"], "1.ELC.5")
        self.assertEqual(action["action"], "自动采用")
        self.assertTrue(action["auto_apply"])

    def test_medium_confidence_never_auto_applies(self):
        candidates = [
            {"category": {"prefix": "1.ELC.5", "name": "传感器"}, "score": 84.0},
            {"category": {"prefix": "1.MEC.6", "name": "连接件"}, "score": 60.0},
        ]
        hierarchy = build_hierarchy_decision(candidates, self.categories)

        action = classification_action(
            {
                "score": 84.0,
                "gap": 24.0,
                "evidence_group_count": 3,
                "level": "中",
                "percent": 78,
            },
            hierarchy,
            conflicts=[],
        )

        self.assertEqual(action["action"], "人工确认")
        self.assertFalse(action["auto_apply"])

    def test_no_candidate_requests_new_category(self):
        hierarchy = build_hierarchy_decision([], self.categories)
        action = classification_action(
            {"score": 0, "gap": 0, "evidence_group_count": 0, "level": "低", "percent": 0},
            hierarchy,
            conflicts=[],
        )

        self.assertEqual(action["action"], "需新增分类")
        self.assertFalse(action["auto_apply"])


if __name__ == "__main__":
    unittest.main()
