from pathlib import Path
import unittest

from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app.database import Base
from app import main
from app.models import MaterialManagementDetail
from app.production_transfers import load_transfer_inputs


class ProjectPlanRetirementTests(unittest.TestCase):
    def test_old_page_and_endpoints_are_not_registered(self):
        old_routes = [route.path for route in main.app.routes if 'project-material-plan' in route.path]
        self.assertEqual(old_routes, [])
        client = TestClient(main.app)
        try:
            self.assertEqual(client.get('/project-material-plan').status_code, 404)
            self.assertEqual(client.get('/api/project-material-plans').status_code, 404)
            self.assertEqual(client.post('/api/project-material-plans', json={}).status_code, 404)
        finally:
            client.close()

    def test_old_tables_are_not_created_or_exposed(self):
        self.assertFalse(any(name.startswith('project_material_plan') for name in Base.metadata.tables))
        self.assertFalse(any(name.startswith('project_material_plan') for name in main.ADMIN_TABLE_MAP))

    def test_platform_has_no_old_module(self):
        engine = create_engine('sqlite://')
        Base.metadata.create_all(engine)
        try:
            with Session(engine) as session:
                self.assertFalse(any(row['id'] == 'project-material-plan' for row in main.platform_modules(session)))
        finally:
            engine.dispose()

    def test_old_files_and_navigation_are_removed(self):
        root = Path(__file__).resolve().parents[1]
        for relative in ('app/project_material_plan.py', 'app/static/project_material_plan.html', 'app/static/project_material_plan.js'):
            self.assertFalse((root / relative).exists(), relative)
        self.assertNotIn('/project-material-plan', (root / 'app/static/platform.html').read_text(encoding='utf-8'))

    def test_transfer_still_honors_imported_allocations(self):
        engine = create_engine('sqlite://')
        Base.metadata.create_all(engine)
        try:
            with Session(engine) as session:
                session.add(MaterialManagementDetail(source_type='已分配', material_code='M001', quantity='2'))
                session.commit()
                self.assertEqual(load_transfer_inputs(session)['reserved_codes'], ['M001'])
        finally:
            engine.dispose()


if __name__ == '__main__':
    unittest.main()
