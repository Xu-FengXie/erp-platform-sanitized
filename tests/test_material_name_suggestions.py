from __future__ import annotations

import unittest

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.main import material_name_suggestion_rows
from app.models import Material


class MaterialNameSuggestionTests(unittest.TestCase):
    def setUp(self):
        engine = create_engine("sqlite:///:memory:", future=True)
        Base.metadata.create_all(engine)
        self.session = sessionmaker(bind=engine, autoflush=False, future=True)()
        self.session.add_all([
            Material(code="A-001", name="安装座", normalized_name="安装座", normalized_spec="", normalized_brand="", category_prefix="1.MEC.1", material_status="使用中"),
            Material(code="A-002", name="安装座", normalized_name="安装座", normalized_spec="", normalized_brand="", category_prefix="1.MEC.1", material_status="使用中"),
            Material(code="A-003", name="夹具", normalized_name="夹具", normalized_spec="", normalized_brand="", category_prefix="1.MEC.1", material_status="使用中"),
            Material(code="A-004", name="夹具", normalized_name="夹具", normalized_spec="", normalized_brand="", category_prefix="1.MEC.1", material_status="使用中"),
            Material(code="A-005", name="夹具", normalized_name="夹具", normalized_spec="", normalized_brand="", category_prefix="1.MEC.1", material_status="使用中"),
            Material(code="A-006", name="安装座", normalized_name="安装座", normalized_spec="", normalized_brand="", category_prefix="1.MEC.2", material_status="使用中"),
            Material(code="A-007", name="过期名称", normalized_name="过期名称", normalized_spec="", normalized_brand="", category_prefix="1.MEC.1", material_status="已禁用"),
        ])
        self.session.commit()

    def tearDown(self):
        self.session.close()

    def test_suggestions_are_scoped_to_category_and_ranked_by_frequency(self):
        self.assertEqual(
            material_name_suggestion_rows(self.session, "1.MEC.1"),
            [
                {"name": "夹具", "count": 3},
                {"name": "安装座", "count": 2},
            ],
        )


if __name__ == "__main__":
    unittest.main()
