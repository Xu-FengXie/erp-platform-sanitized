import os
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base, get_session
from app.main import app
from app.models import Material, MaterialCategory


def add_category(
    session,
    prefix,
    name,
    parent_prefix=None,
    material_count=0,
    disabled_material_count=0,
    pending_material_count=0,
    marked_material_count=0,
):
    session.add(
        MaterialCategory(
            prefix=prefix,
            name=name,
            full_name=f"分类_{name}",
            parent_prefix=parent_prefix,
            level=len(prefix.split(".")),
            material_count=material_count,
            disabled_material_count=disabled_material_count,
            pending_material_count=pending_material_count,
            marked_material_count=marked_material_count,
        )
    )


def add_material(session, index, category_prefix="1.MEC.1"):
    code = f"{category_prefix}.{index:03d}"
    session.add(
        Material(
            code=code,
            name=f"测试物料{index:03d}",
            full_name=f"测试分类_测试物料{index:03d}",
            spec=f"MODEL-{index:03d}",
            brand="测试品牌",
            material_attr="外购",
            unit="个",
            category_prefix=category_prefix,
            category_full_name="测试分类",
            serial_number=index,
            serial_width=3,
            normalized_name=f"测试物料{index:03d}",
            normalized_spec=f"model-{index:03d}",
            normalized_brand="测试品牌",
        )
    )


class PlatformPaginationTests(unittest.TestCase):
    def setUp(self):
        engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
            future=True,
        )
        Base.metadata.create_all(engine)
        self.session_factory = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)
        self.session = self.session_factory()

        add_category(self.session, "1", "原材料", material_count=0)
        add_category(self.session, "1.MEC", "机械类", "1", material_count=0)
        add_category(self.session, "1.MEC.1", "连接件", "1.MEC", material_count=125)
        add_category(
            self.session,
            "1.MEC.1.01",
            "接头",
            "1.MEC.1",
            material_count=75,
            disabled_material_count=2,
            pending_material_count=3,
            marked_material_count=1,
        )
        add_category(self.session, "1.MEC.1.02", "法兰", "1.MEC.1", material_count=50)
        for index in range(1, 126):
            add_material(self.session, index)
        self.session.commit()

        def override_session():
            yield self.session

        app.dependency_overrides[get_session] = override_session
        self.client = TestClient(app)

    def tearDown(self):
        app.dependency_overrides.clear()
        self.session.close()

    def test_material_management_page_contract(self):
        response = self.client.get("/api/material-management/items?page=2&page_size=50")

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(len(payload["rows"]), 50)
        self.assertEqual(payload["rows"][0]["code"], "1.MEC.1.051")
        self.assertEqual(payload["total"], 125)
        self.assertEqual(payload["page"], 2)
        self.assertEqual(payload["page_size"], 50)
        self.assertEqual(payload["pages"], 3)

    def test_material_management_legacy_limit_remains_supported(self):
        response = self.client.get("/api/material-management/items?limit=10")

        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.json()["rows"]), 10)

    def test_admin_table_page_contract_and_page_clamping(self):
        response = self.client.get("/api/admin/table/materials?page=99&page_size=50")

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(len(payload["rows"]), 25)
        self.assertEqual(payload["total"], 125)
        self.assertEqual(payload["page"], 3)
        self.assertEqual(payload["page_size"], 50)
        self.assertEqual(payload["pages"], 3)

    def test_aging_analysis_page_contract_and_page_clamping(self):
        for index in range(1, 126):
            material = self.session.scalar(select(Material).where(Material.code == f"1.MEC.1.{index:03d}"))
            material.inventory_value = "100"
            material.stale_qty = "1"
            material.stale_value = "100"
        self.session.commit()

        response = self.client.get("/api/aging-analysis?page=99&page_size=50")

        self.assertEqual(response.status_code, 200)
        payload = response.json()
        self.assertEqual(len(payload["rows"]), 25)
        self.assertEqual(payload["total"], 125)
        self.assertEqual(payload["page"], 3)
        self.assertEqual(payload["page_size"], 50)
        self.assertEqual(payload["pages"], 3)

    def test_shallow_tree_depth_zero_returns_roots_only(self):
        response = self.client.get("/api/tree?max_depth=0")

        self.assertEqual(response.status_code, 200)
        roots = response.json()
        self.assertEqual([row["prefix"] for row in roots], ["1"])
        self.assertEqual(roots[0]["children"], [])
        self.assertTrue(roots[0]["has_children"])
        self.assertEqual(roots[0]["subtree_material_count"], 250)

    def test_shallow_tree_depth_one_stops_after_direct_children(self):
        roots = self.client.get("/api/tree?max_depth=1").json()

        self.assertEqual([row["prefix"] for row in roots[0]["children"]], ["1.MEC"])
        self.assertEqual(roots[0]["children"][0]["children"], [])

    def test_category_children_are_direct_only(self):
        response = self.client.get("/api/category-children", params={"parent_prefix": "1.MEC.1"})

        self.assertEqual(response.status_code, 200)
        rows = response.json()
        self.assertEqual([row["prefix"] for row in rows], ["1.MEC.1.01", "1.MEC.1.02"])
        self.assertTrue(all(row["parent_prefix"] == "1.MEC.1" for row in rows))
        self.assertTrue(all("has_children" in row for row in rows))
        self.assertTrue(all("children" not in row for row in rows))
        self.assertEqual(rows[0]["disabled_material_count"], 2)
        self.assertEqual(rows[0]["pending_material_count"], 3)
        self.assertEqual(rows[0]["marked_material_count"], 1)

    def test_category_options_are_lightweight(self):
        response = self.client.get("/api/category-options")

        self.assertEqual(response.status_code, 200)
        rows = response.json()
        self.assertEqual(len(rows), 5)
        self.assertEqual(set(rows[0]), {"prefix", "name", "full_name"})

    def test_share_readonly_allows_new_read_endpoints(self):
        with patch.dict(os.environ, {"MATERIAL_SHARE_READONLY": "1"}):
            children = self.client.get("/api/category-children", params={"parent_prefix": "1"})
            options = self.client.get("/api/category-options")

        self.assertEqual(children.status_code, 200)
        self.assertEqual(options.status_code, 200)


if __name__ == "__main__":
    unittest.main()
