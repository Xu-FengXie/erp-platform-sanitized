from __future__ import annotations

import json
import os
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

import app.main as main
from app.database import Base
from app.models import MaterialCategory, NewMaterialSummary


class SummaryInlineEditTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        Base.metadata.create_all(self.engine)
        self.session = sessionmaker(bind=self.engine)()
        main.app.dependency_overrides[main.get_session] = lambda: self.session
        self.client = TestClient(main.app)
        self.row = NewMaterialSummary(source_fingerprint="source", material_name="安装板", spec="PP-1",
            brand="原品牌", product_desc="原描述", unit="个", category_prefix="1.MEC.1.01",
            suggested_code="1.MEC.1.01.001", approval_status="待审批")
        self.session.add(self.row)
        self.session.commit()

    def tearDown(self):
        main.app.dependency_overrides.clear()
        self.client.close()
        self.session.close()
        self.engine.dispose()

    def update(self, values):
        return self.client.patch(f"/api/new-material-summary/{self.row.id}", json={"values": values})

    def test_pending_values_save_cleanly_and_export_uses_edits(self):
        response = self.update({"material_name": " 新名称\r\n", "spec": " PP-2 ",
            "product_desc": "", "brand": " 新品牌 ", "unit": " 件 "})
        self.assertEqual(response.status_code, 200, response.text)
        data = response.json()
        self.assertEqual(data["material_name"], "新名称")
        self.assertEqual(data["brand"], "新品牌")
        self.assertEqual(data["product_desc"], "")
        self.assertEqual(data["approval_status"], "待审批")
        self.session.refresh(self.row)
        exported = main.kingdee_material_import_row(self.row, None)
        self.assertEqual(exported["名称"], "新名称")
        self.assertEqual(exported["规格型号"], "PP-2")
        self.assertEqual(exported["产品描述"], "")

    def test_archived_rows_cannot_be_edited(self):
        self.row.approval_status = "已批准"
        self.session.commit()
        response = self.update({"brand": "不能写入"})
        self.assertEqual(response.status_code, 409, response.text)
        self.session.refresh(self.row)
        self.assertEqual(self.row.brand, "原品牌")

    def test_invalid_fields_and_empty_name_are_atomic(self):
        for values in ({"approval_status": "已批准"}, {"brand": "不要保存", "material_name": "  "},
                       {"unit": ""}, {"spec": "x" * 501}):
            response = self.update(values)
            self.assertEqual(response.status_code, 400, response.text)
            self.session.refresh(self.row)
            self.assertEqual(self.row.brand, "原品牌")

    def test_share_service_cannot_edit_summary(self):
        with patch.dict(os.environ, {"MATERIAL_SHARE_READONLY": "1"}):
            self.assertEqual(self.update({"brand": "外部修改"}).status_code, 403)

    def test_resync_preserves_manual_edits_and_source_identity(self):
        item = {"material_name": "安装板", "spec": "PP-1", "brand": "原品牌", "product_desc": "原描述",
                "unit": "个", "category_prefix": "1.MEC.1.01", "material_code": "1.MEC.1.01.待编码"}
        self.row.source_fingerprint = main.new_material_summary_fingerprint(item)
        self.session.add(MaterialCategory(prefix="1.MEC.1.01", name="机加", level=4))
        self.session.commit()
        self.assertEqual(self.update({"material_name": "人工名称", "brand": "人工品牌", "product_desc": ""}).status_code, 200)
        with patch.object(main, "ensure_new_material_summary_classification", return_value=None):
            main.sync_new_material_summary_records(self.session, [{"source_type": "template", "source_id": "source.xlsx",
                "item_id": 1, "request_no": "PR-1", "item": item}])
        self.session.refresh(self.row)
        self.assertEqual(self.session.query(NewMaterialSummary).count(), 1)
        self.assertEqual(self.row.material_name, "人工名称")
        self.assertEqual(self.row.brand, "人工品牌")
        self.assertEqual(self.row.product_desc, "")
        self.assertEqual(json.loads(self.row.source_details)[0]["application_no"], "PR-1")


if __name__ == "__main__":
    unittest.main()
