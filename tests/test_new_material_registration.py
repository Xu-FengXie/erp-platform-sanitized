from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from test_new_material_summary import make_session
from app import main
from app.models import Material, MaterialCategory, NewMaterialSummary, DemandItem, DemandRequest, Project
from app.demand_workflow import create_demand_request, decide_demand_request, synchronize_demand_material_items


class NewMaterialRegistrationTests(TestCase):
    def setUp(self):
        self.session = make_session()
        self.session.add(MaterialCategory(prefix="1.MEC.1.01", name="安装件", full_name="安装件", level=4, parent_prefix="1.MEC.1", material_serial_width=3))
        self.row = NewMaterialSummary(source_fingerprint="registration", suggested_code="1.MEC.1.01.001", category_prefix="1.MEC.1.01", material_name="安装座", spec="TEST-01", product_name="Mount", product_desc_en="Test mount", brand_en="Test", approval_status="待新增")
        self.session.add(self.row)
        self.session.commit()

    def tearDown(self):
        self.session.close()

    def test_export_does_not_complete_registration(self):
        with TemporaryDirectory() as folder, patch.object(main, "write_kingdee_material_xls", return_value={"file": str(Path(folder) / "material.xls"), "rows": 1}) as writer:
            main.export_approved_kingdee_material_file(self.session, {"output_folder": folder, "template_path": str(Path(folder) / "template.xls")}, [self.row.id])
        self.assertEqual(self.row.approval_status, "待新增")
        self.assertTrue(self.row.export_file)
        self.assertEqual(writer.call_args.args[2][0]["代码"], self.row.suggested_code)

    def test_master_match_completes_registration_but_collision_does_not(self):
        master = Material(code=self.row.suggested_code, name="安装座", spec="WRONG", category_prefix="1.MEC.1.01", normalized_name="安装座", normalized_spec="wrong", normalized_brand="")
        self.session.add(master)
        self.session.commit()
        self.assertEqual(main.list_new_material_summary(self.session)[0]["approval_status"], "待新增")
        master.spec = self.row.spec
        self.session.commit()
        result = main.list_new_material_summary(self.session, status="已新增")
        self.assertEqual(len(result), 1)
        self.assertEqual(result[0]["product_name"], "Mount")
        self.assertEqual(result[0]["product_desc_en"], "Test mount")
        self.assertEqual(result[0]["brand_en"], "Test")

    def test_confirmed_master_binds_demand_without_approving_it(self):
        self.session.add(Project(source_code="TEST", project_code="TEST", project_name="测试项目", full_name="测试项目", status="进行中"))
        self.session.commit()
        receipt = create_demand_request(self.session, {"applicant_name": "测试", "project_no": "TEST", "project_name": "测试项目", "required_date": "2026-12-01", "purpose": "测试", "items": [{"material_code": "1.MEC.1.01", "category_prefix": "1.MEC.1.01", "material_name": "安装座", "spec": "TEST-01", "quantity": "2", "is_new_material": True}]}, idempotency_key="registration-test")
        demand = self.session.query(DemandRequest).filter_by(flow_no=receipt["flow_no"]).one()
        item = self.session.query(DemandItem).filter_by(demand_id=demand.id).one()
        self.row.source_demand_item_ids = f"[{item.id}]"
        self.session.add(Material(code=self.row.suggested_code, name=self.row.material_name, spec=self.row.spec, category_prefix=self.row.category_prefix, normalized_name=self.row.material_name, normalized_spec=self.row.spec, normalized_brand="", unit="个"))
        self.session.commit()
        synchronize_demand_material_items(self.session)
        self.assertEqual(item.final_material_code, self.row.suggested_code)
        self.assertEqual(item.status, "待提单")
        self.assertEqual(self.row.approval_status, "已新增")
        self.session.commit()
        decide_demand_request(self.session, demand.id, action="批准", operator="PMC")
        self.assertEqual(item.status, "待请购")

    def test_legacy_export_with_existing_code_is_completed_with_warning(self):
        self.row.approval_status = "已导出"
        self.session.add(Material(code=self.row.suggested_code, name=self.row.material_name, spec="OTHER", category_prefix=self.row.category_prefix, normalized_name=self.row.material_name, normalized_spec="other", normalized_brand=""))
        self.session.commit()
        result = main.list_new_material_summary(self.session, status="已新增")
        self.assertEqual(len(result), 1)
        self.assertIn("不一致", result[0]["approval_note"])
