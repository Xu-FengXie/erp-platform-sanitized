from __future__ import annotations

import unittest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base, get_session
from app.drawing_group_settings import default_groups, resolve_group
from app.main import app, build_drawing_import_plan, share_readonly_allowed
from app.drawing_import import parse_drawing_filename
from app.models import Drawing, DrawingAuditLog


class ConfigurableGroupTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        Base.metadata.create_all(self.engine)
        self.session = sessionmaker(bind=self.engine)()
        def session_dependency():
            try:
                yield self.session
            finally:
                self.session.rollback()
        app.dependency_overrides[get_session] = session_dependency
        self.client = TestClient(app)

    def tearDown(self):
        app.dependency_overrides.clear()
        self.session.close()
        self.engine.dispose()

    def test_default_packaging_and_material_rules(self):
        groups = default_groups()
        for number, code, expected in (("DEMO-PKG-01-0001A", "", ["机械", "包材"]),
                                       ("DEMO-OPT-1", "1.DEMO.E.1.001", ["电气"]),
                                       ("DEMO-MECH-001", "1.DEMO.M.6.001", ["机械", "机加"]),
                                       ("DEMO-MECH-SHEET-001", "1.DEMO.M.6.001", ["机械", "其它"]),
                                       ("DEMO-MECH-001", "", ["待归类"]),
                                       ("DEMO-MECH-001", "1.DEMO.MX.001", ["待归类"])):
            self.assertEqual(resolve_group(number, code, "", groups)["group_path"], expected)
        self.assertEqual(resolve_group("DEMO-PKG-01-0001A", "", "optical", groups)["group_path"], ["光学"])

    def test_edit_hierarchy_rules_priority_and_public_sync(self):
        config = self.client.get("/api/drawing-groups").json()
        self.assertEqual(self.client.get("/api/public/drawings/groups").json(), config)
        config["groups"].append({"id": "electrical-cable", "name": "线缆", "parent_id": "electrical",
                                  "rules": [{"drawing_prefix": "CB-", "priority": 50}]})
        response = self.client.put("/api/drawing-groups", json=config)
        self.assertEqual(response.status_code, 200, response.text)
        updated = response.json()
        self.assertEqual(resolve_group("CB-01", "", "", updated["groups"])["group_path"], ["电气", "线缆"])
        self.assertEqual(self.client.get("/api/public/drawings/groups").json(), updated)
        self.assertEqual(self.client.put("/api/drawing-groups", json=config).status_code, 409)
        self.assertEqual(self.session.scalar(select(DrawingAuditLog.action_type)), "分类规则调整")
        self.assertTrue(share_readonly_allowed("GET", "/api/public/drawings/groups"))
        self.assertFalse(share_readonly_allowed("PUT", "/api/drawing-groups"))
        self.assertFalse(share_readonly_allowed("POST", "/api/drawing-groups/assign"))

    def test_rule_conditions_are_combined_and_disabled_rules_do_not_match(self):
        groups = default_groups()
        groups.append({"id": "special", "name": "专用包材", "parent_id": "mechanical-packaging",
                       "rules": [{"material_prefix": "1.DEMO.M", "drawing_prefix": "DEMO-PKG-", "keywords": ["BOX", "CASE"],
                                  "priority": 100, "enabled": True}]})
        self.assertEqual(resolve_group("DEMO-PKG-BOX-001", "1.DEMO.M.1.001", "", groups)["group_id"], "special")
        for number, code in (("DEMO-PKG-BOX-001", "1.DEMO.O.1.001"), ("DEMO-PKG-BOXING-001", "1.DEMO.M.1.001"), ("DEMO-BOX-001", "1.DEMO.M.1.001")):
            self.assertNotEqual(resolve_group(number, code, "", groups)["group_id"], "special")
        groups[-1]["rules"][0]["enabled"] = False
        self.assertEqual(resolve_group("DEMO-PKG-BOX-001", "1.DEMO.M.1.001", "", groups)["group_id"], "mechanical-packaging")

    def test_manual_assignment_and_return_to_auto(self):
        for number in ("DEMO-PKG-01-0001A", "DEMO-PKG-01-0002A"):
            response = self.client.post("/api/drawings", json={"drawing_no": number})
            self.assertEqual(response.status_code, 200, response.text)
        numbers = ["DEMO-PKG-01-0001A", "demo-pkg-01-0002a"]
        response = self.client.post("/api/drawing-groups/assign", json={"drawing_nos": numbers, "group_id": "optical"})
        self.assertEqual(response.json(), {"updated": 2})
        rows = self.client.get("/api/drawings").json()
        self.assertTrue(all(row["group"] == "光学" and row["grouping_mode"] == "手动指定" for row in rows))
        config = self.client.get("/api/drawing-groups").json()
        config["groups"] = [group for group in config["groups"] if group["id"] != "optical"]
        self.assertEqual(self.client.put("/api/drawing-groups", json=config).status_code, 400)
        self.assertEqual(self.client.post("/api/drawing-groups/assign", json={"drawing_nos": numbers, "group_id": ""}).status_code, 200)
        self.assertTrue(all(row["group_path"] == ["机械", "包材"] for row in self.client.get("/api/drawings").json()))
        self.assertEqual(self.client.post("/api/drawing-groups/assign", json={"drawing_nos": numbers, "group_id": "missing"}).status_code, 400)

    def test_validate_cycles_names_missing_parents_and_rules(self):
        for groups in ([{"id": "a", "name": "A", "parent_id": "a"}],
                       [{"id": "a", "name": "../bad"}], [{"id": "a", "name": "CON"}],
                       [{"id": "a", "name": "A", "parent_id": "missing"}],
                       [{"id": "a", "name": "A"}, {"id": "b", "name": "A"}]):
            response = self.client.put("/api/drawing-groups", json={"version": 0, "groups": groups})
            self.assertEqual(response.status_code, 400, response.text)
        response = self.client.post("/api/drawings", json={"drawing_no": "DEMO-PKG-01-0003A", "group_override": "missing"})
        self.assertEqual(response.status_code, 400)
        self.assertEqual(self.session.scalars(select(Drawing)).all(), [])

    def test_new_prefix_rule_also_enables_import_filename_recognition(self):
        config = self.client.get("/api/drawing-groups").json()
        config["groups"].append({"id": "custom-pack", "name": "定制包装", "parent_id": "mechanical",
                                  "rules": [{"drawing_prefix": "PACK-", "priority": 50}]})
        response = self.client.put("/api/drawing-groups", json=config)
        self.assertEqual(response.status_code, 200, response.text)
        entry = {"filename": "PACK-01-0001A 包装箱.pdf", "original_filename": "PACK-01-0001A 包装箱.pdf",
                 "file_type": "pdf", "sha256": "a" * 64}
        plan = build_drawing_import_plan(self.session, [entry])
        self.assertEqual(plan["items"][0]["drawing_no"], "PACK-01-0001A")
        self.assertEqual(plan["items"][0]["status"], "新增")
        self.assertEqual(parse_drawing_filename(entry["filename"], drawing_prefixes=["PACK-"])["name_cn"], "包装箱")
        self.assertIsNone(parse_drawing_filename("PACK-报价单.pdf", drawing_prefixes=["PACK-"]))
        config = response.json()
        config["groups"][-1]["parent_id"] = "electrical"
        config["groups"][-1]["name"] = "电气包装"
        response = self.client.put("/api/drawing-groups", json=config)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(resolve_group("PACK-01-0001A", "", "", response.json()["groups"])["group_path"], ["电气", "电气包装"])


if __name__ == "__main__":
    unittest.main()
