import unittest

from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session

from app import main
from app.database import Base
from app.models import BomItem, Drawing, DrawingFile, Material


class ShareQuerySpecLinksTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite:///:memory:")
        Base.metadata.create_all(self.engine)
        self.session = Session(self.engine)
        self.session.add_all([Material(code=code, name=code, spec=spec, brand=brand,
            category_prefix="1.TEST", normalized_name=code, normalized_spec=spec, normalized_brand=brand)
            for code, spec, brand in [("CUSTOM", "DEMO-LEGACY-910001", ""), ("STD", "SM1", "索雷博"),
                                     ("UNKNOWN", "MODEL-X", ""), ("PENDING", "DEMO-LEGACY-910002", "")]])
        for code, spec in [("CUSTOM", "DEMO-LEGACY-910001"), ("STD", "SM1"), ("UNKNOWN", "MODEL-X"), ("PENDING", "DEMO-LEGACY-910002")]:
            self.session.add(BomItem(bom_code="FG", parent_code="FG", child_code=code, child_spec=spec,
                                     quantity="1", level="1", status="使用中"))
        for number, status in [("DEMO-LEGACY-910001", "已生效"), ("DEMO-LEGACY-910002", "待生效")]:
            drawing = Drawing(drawing_no=number, drawing_no_key=number.lower(), status=status, current_revision="001")
            self.session.add(drawing)
            self.session.flush()
            pdf = DrawingFile(drawing_id=drawing.id, file_type="pdf", revision="001", status=status, is_current=True)
            self.session.add(pdf)
            self.session.flush()
            if number == "DEMO-LEGACY-910001":
                self.current_pdf_id = pdf.id
        self.session.commit()

    def tearDown(self):
        self.session.close()
        self.engine.dispose()

    def assert_links(self, rows, code_field):
        indexed = {row[code_field]: row for row in rows}
        self.assertEqual(indexed["CUSTOM"]["drawing_preview_url"], f"/api/public/drawings/DEMO-LEGACY-910001/preview?v={self.current_pdf_id}")
        self.assertEqual(indexed["STD"]["spec_link_context"]["brand"], "索雷博")
        self.assertEqual(indexed["UNKNOWN"]["drawing_preview_url"], "")
        self.assertEqual(indexed["PENDING"]["drawing_preview_url"], "")

    def test_both_public_bom_views_get_batch_link_metadata(self):
        for view in ["multilevel", "terminal"]:
            with self.subTest(view=view):
                result = main.public_bom_detail("FG", view=view, session=self.session)
                self.assert_links(result["rows"], "child_code")

    def test_link_enrichment_uses_batch_queries_not_one_query_per_row(self):
        statements = []
        def record(connection, cursor, statement, parameters, context, executemany):
            statements.append(statement)
        event.listen(self.engine, "before_cursor_execute", record)
        try:
            rows = [{"material_code": "STD", "spec": "DEMO-LEGACY-910001"} for _ in range(200)]
            main.enrich_material_spec_links(self.session, rows, code_field="material_code", lookup_master=True)
        finally:
            event.remove(self.engine, "before_cursor_execute", record)
        self.assertEqual(len(statements), 3)
        self.assertTrue(all(row["drawing_preview_url"] for row in rows))
