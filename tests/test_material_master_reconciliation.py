import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from fastapi import HTTPException
from openpyxl import Workbook
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from app.database import Base
from app.demand_workflow import assign_demand_final_code, create_demand_request, decide_demand_item, convert_approved_demands
from app.importer import material_status_from_row, refresh_material_master_data, recompute_material_review_statuses
from app.main import (
    MaterialSuggestRequest, PurchaseRequisitionLineRequest,
    build_duplicate_groups, duplicate_count, duplicate_identity_count,
    material_duplicates, lookup_bom_material, purchase_requisition_item_values,
)
from app.models import BomItem, DemandItem, DemandRequest, DuplicateReview, Material, Project


class MaterialMasterReconciliationTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine('sqlite://')
        Base.metadata.create_all(self.engine)
        self.session = Session(self.engine, autoflush=False)
        self.temp = TemporaryDirectory()
        self.path = Path(self.temp.name) / 'materials.xlsx'
        self.backups = Path(self.temp.name) / 'backups'

    def tearDown(self):
        self.session.close()
        self.engine.dispose()
        self.temp.cleanup()

    def material(self, code, status='使用中', name='支架', spec='PP-001'):
        item = Material(code=code, name=name, spec=spec, brand='',
            category_prefix='1.MEC.1', normalized_name=name.casefold(),
            normalized_spec=spec.casefold(), normalized_brand='', material_status=status)
        self.session.add(item)
        self.session.commit()
        return item

    def workbook(self, rows, headers=None):
        book = Workbook()
        sheet = book.active
        sheet.append(headers or ['代码', '名称', '规格型号', '使用状态_FName', '是否禁用'])
        for row in rows:
            sheet.append(row)
        book.save(self.path)
        book.close()

    def refresh(self):
        with patch('app.importer.MATERIAL_SYNC_BACKUP_DIR', self.backups, create=True):
            return refresh_material_master_data(self.session, self.path)

    def test_complete_source_removes_absent_material_and_backs_it_up(self):
        self.material('1.MEC.1.001')
        removed = self.material('1.MEC.1.002')
        removed_id = removed.id
        self.session.add(DuplicateReview(group_type='spec', group_key='pp-001', status='已修正'))
        self.session.add(BomItem(bom_code='B-1', child_code=removed.code, quantity='2'))
        self.session.commit()
        self.workbook([['1.MEC.1.001', '新名称', 'NEW-1', '使用', 0]])

        result = self.refresh()

        self.assertEqual([m.code for m in self.session.scalars(select(Material))], ['1.MEC.1.001'])
        self.assertEqual(self.session.scalar(select(Material)).name, '新名称')
        self.assertEqual(result['removed_materials'], 1)
        self.assertEqual(result['removed_codes'], ['1.MEC.1.002'])
        backup = json.loads(Path(result['backup_file']).read_text(encoding='utf-8'))
        self.assertEqual(backup['removed_materials'][0]['id'], removed_id)
        self.assertEqual(backup['removed_materials'][0]['spec'], 'PP-001')
        self.assertEqual(len(self.session.scalars(select(BomItem)).all()), 1)
        self.assertEqual(self.session.scalar(select(DuplicateReview)).status, '已修正')

    def test_bad_or_empty_source_cannot_change_existing_data(self):
        self.material('1.MEC.1.001')
        cases = [([], None), ([['x', '名称']], ['其它代码', '其它名称']),
                 ([['1.MEC', '分类', '', '', 0]], None)]
        for rows, headers in cases:
            with self.subTest(rows=rows):
                self.workbook(rows, headers)
                with self.assertRaises(ValueError):
                    self.refresh()
                self.assertEqual(len(self.session.scalars(select(Material)).all()), 1)
        self.path.unlink()
        with self.assertRaises(ValueError):
            self.refresh()

    def test_conflicting_duplicate_code_stops_sync_before_deleting(self):
        self.material('1.MEC.1.003')
        self.workbook([['1.MEC.1.001', '支架', 'P1'], ['1.MEC.1.001', '不同名称', 'P2']])
        with self.assertRaisesRegex(ValueError, '重复|冲突'):
            self.refresh()
        self.assertIsNotNone(self.session.scalar(select(Material).where(Material.code == '1.MEC.1.003')))

    def test_derived_data_failure_rolls_back_source_changes(self):
        self.material('1.MEC.1.001')
        self.material('1.MEC.1.002')
        self.workbook([['1.MEC.1.001', '新名称', 'NEW-1', '使用', 0]])
        with patch('app.importer.rebuild_category_knowledge_cards', side_effect=RuntimeError('测试失败')):
            with self.assertRaises(RuntimeError):
                self.refresh()
        self.session.rollback()
        self.assertEqual(len(self.session.scalars(select(Material)).all()), 2)
        self.assertEqual(self.session.scalar(select(Material).where(Material.code == '1.MEC.1.001')).name, '支架')

    def test_unused_status_and_disabled_precedence(self):
        for column in ('使用状态', '使用状态_FName'):
            self.assertEqual(material_status_from_row({column: ' 未使用\r\n '}), '未使用')
        self.assertEqual(material_status_from_row({'使用状态_FName': '使用'}), '使用中')
        self.assertEqual(material_status_from_row({'使用状态_FName': '未使用', '是否禁用': '1'}), '已禁用')

    def test_unused_is_excluded_from_all_duplicate_groups(self):
        active = self.material('1.MEC.1.001')
        self.material('1.MEC.1.002', status='未使用')
        self.assertEqual(duplicate_count(self.session, Material.normalized_spec), 0)
        self.assertEqual(duplicate_identity_count(self.session), 0)
        for group in ('name', 'spec', 'identity'):
            self.assertEqual(build_duplicate_groups(self.session, group, None), [])
        duplicates = material_duplicates(self.session, MaterialSuggestRequest(name='支架', spec='PP-001'))
        self.assertEqual([r['code'] for r in duplicates['spec']], [active.code])
        recompute_material_review_statuses(self.session)
        self.assertEqual(active.review_status, '正常')

    def test_bom_selection_rejects_unused_and_disabled(self):
        for index, status in enumerate(('未使用', '已禁用')):
            item = self.material(f'1.MEC.1.00{index + 1}', status=status)
            with self.subTest(status=status), self.assertRaises(HTTPException):
                lookup_bom_material(self.session, item.code)

    def test_demand_submission_rejects_inactive_master_before_creating_record(self):
        self.session.add(Project(project_code='P-001', project_name='测试项目', status='进行中'))
        self.session.commit()
        for index, status in enumerate(('未使用', '已禁用')):
            item = self.material(f'1.MEC.1.00{index + 1}', status=status)
            payload = {'applicant_name': '测试人', 'project_no': 'P-001', 'items': [{'material_code': item.code, 'quantity': '1'}]}
            with self.subTest(status=status), self.assertRaisesRegex(ValueError, status):
                create_demand_request(self.session, payload, idempotency_key=f'test-inactive-{index}-12345678')
        self.assertEqual(len(self.session.scalars(select(DemandRequest)).all()), 0)

    def test_direct_purchase_rejects_inactive_master(self):
        for index, status in enumerate(('未使用', '已禁用')):
            item = self.material(f'1.MEC.1.00{index + 1}', status=status)
            with self.subTest(status=status):
                with self.assertRaises(HTTPException) as exc:
                    purchase_requisition_item_values(self.session, PurchaseRequisitionLineRequest(material_code=item.code, quantity='1'), line_no=1)
                self.assertEqual(exc.exception.status_code, 400)

    def test_historical_purchase_remains_readable_when_master_becomes_unused(self):
        item = self.material('1.MEC.1.001', status='未使用')
        values = purchase_requisition_item_values(self.session,
            PurchaseRequisitionLineRequest(material_code=item.code, quantity='1'),
            line_no=1, allow_inactive=True)
        self.assertEqual(values['material_code'], item.code)
        self.assertIn('未使用', values['risk_message'])

    def test_usage_status_changes_are_synchronized_in_both_directions(self):
        self.material('1.MEC.1.001')
        for status, expected in [('未使用', '未使用'), ('使用', '使用中')]:
            self.workbook([['1.MEC.1.001', '支架', 'PP-001', status, 0]])
            result = self.refresh()
            self.assertEqual(self.session.scalar(select(Material)).material_status, expected)
            self.assertEqual(result['removed_materials'], 0)

    def demand(self, code, *, is_new=False):
        self.session.add(Project(project_code='P-001', project_name='测试项目', status='进行中'))
        self.session.commit()
        created = create_demand_request(self.session, {
            'applicant_name': '测试人', 'project_no': 'P-001',
            'items': [{'material_code': code, 'quantity': '1', 'spec': 'NEW-TEST', 'is_new_material': is_new}],
        }, idempotency_key='reconciliation-demand-12345678')
        return self.session.scalar(select(DemandItem).where(DemandItem.demand_id == created['id']))

    def test_final_code_assignment_rejects_unused_master(self):
        master = self.material('1.MEC.1.001', status='未使用')
        item = self.demand('NEW-PENDING', is_new=True)
        with self.assertRaisesRegex(ValueError, '未使用'):
            assign_demand_final_code(self.session, item.id, final_material_code=master.code, operator='测试人')

    def test_approval_rechecks_master_state(self):
        master = self.material('1.MEC.1.001')
        item = self.demand(master.code)
        master.material_status = '未使用'
        self.session.commit()
        with self.assertRaisesRegex(ValueError, '未使用'):
            decide_demand_item(self.session, item.id, action='批准', approved_qty='1', operator='测试人')

    def test_conversion_rechecks_master_state(self):
        master = self.material('1.MEC.1.001')
        item = self.demand(master.code)
        decide_demand_item(self.session, item.id, action='批准', approved_qty='1', operator='测试人')
        master.material_status = '未使用'
        self.session.commit()
        with self.assertRaisesRegex(ValueError, '未使用'):
            convert_approved_demands(self.session, [item.demand_id], operator='测试人')


if __name__ == '__main__':
    unittest.main()
