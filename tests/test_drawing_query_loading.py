from __future__ import annotations

from datetime import datetime
import unittest
from unittest.mock import patch
from urllib.parse import quote

from fastapi.testclient import TestClient
from fastapi.responses import Response
from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import Base, get_session
from app.main import app, rebuild
from app.models import Drawing, DrawingFile, Material


class DrawingQueryLoadingTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        Base.metadata.create_all(self.engine)
        self.session = sessionmaker(bind=self.engine)()
        app.dependency_overrides[get_session] = lambda: self.session
        self.client = TestClient(app)
        stamp = datetime(2026, 11, 19)
        for number in range(24):
            drawing = Drawing(drawing_no=f"QA-{number:03}", drawing_no_key=f"qa-{number:03}", status="已生效", current_revision="001", created_at=stamp, updated_at=stamp)
            self.session.add(drawing)
            self.session.flush()
            for version, status in (("001", "已生效"), ("002", "待生效")):
                self.session.add(DrawingFile(drawing_id=drawing.id, revision=version, file_type="pdf", status=status, is_current=version == "001", original_filename=f"QA-{number:03}.pdf", uploaded_at=stamp))
        self.session.commit()

    def tearDown(self):
        app.dependency_overrides.clear()
        self.session.close()
        self.engine.dispose()

    def test_compact_list_has_no_files_and_only_effective_summary(self):
        response = self.client.get("/api/public/drawings?compact=1")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(len(response.json()), 24)
        first = response.json()[0]
        self.assertNotIn("files", first)
        self.assertEqual(first["file_count"], 1)
        self.assertTrue(first["has_pdf"])
        self.assertEqual(first["current_revision"], "001")
        self.assertNotIn("pending_revision", first)

    def test_public_list_does_not_synchronize_or_write_material_links(self):
        with patch("app.main.sync_drawing_material_links", side_effect=AssertionError("read query must not write links")):
            response = self.client.get("/api/public/drawings?compact=1")
        self.assertEqual(response.status_code, 200)

    def test_file_query_count_is_bounded_independently_of_list_size(self):
        statements = []

        def capture(_connection, _cursor, statement, _parameters, _context, _many):
            if statement.lstrip().lower().startswith("select"):
                statements.append(statement)

        event.listen(self.engine, "before_cursor_execute", capture)
        try:
            response = self.client.get("/api/public/drawings")
        finally:
            event.remove(self.engine, "before_cursor_execute", capture)
        self.assertEqual(response.status_code, 200)
        file_queries = [statement for statement in statements if "FROM drawing_files" in statement]
        self.assertLessEqual(len(file_queries), 2, len(file_queries))
        self.assertEqual(len(response.json()[0]["files"]), 1)

    def test_details_still_include_only_effective_files_and_public_links(self):
        response = self.client.get("/api/public/drawings/QA-000")
        self.assertEqual(response.status_code, 200)
        row = response.json()
        self.assertEqual(len(row["files"]), 1)
        self.assertTrue(row["files"][0]["preview_url"].startswith("/api/public/drawings/"))
        self.assertEqual(row["current_revision"], "001")

    def test_public_details_and_file_routes_accept_separators_in_drawing_number(self):
        drawing = self.session.query(Drawing).filter_by(drawing_no="QA-000").one()
        drawing.drawing_no = "A/01 #图"
        drawing.drawing_no_key = drawing.drawing_no.lower()
        self.session.commit()
        encoded = quote(drawing.drawing_no, safe="")
        response = self.client.get(f"/api/public/drawings/{encoded}")
        self.assertEqual(response.status_code, 200, response.text)
        row = response.json()
        with patch("app.main.drawing_file_response", return_value=Response(b"%PDF-1.4", media_type="application/pdf")) as serve:
            for url in (row["files"][0]["preview_url"], row["files"][0]["download_url"], f"/api/public/drawings/{encoded}/preview"):
                self.assertEqual(self.client.get(url).status_code, 200, url)
            self.assertEqual(serve.call_count, 3)
            drawing.status = "待生效"
            self.session.commit()
            self.assertEqual(self.client.get(row["files"][0]["preview_url"]).status_code, 404)
            self.assertEqual(serve.call_count, 3)

    def test_rebuild_links_new_material_before_public_summary_is_queried(self):
        self.session.add(Material(code="1.DEMO.M.6.1.01.9999", name="重建导入物料", spec="QA-000", category_prefix="1.DEMO.M.6.1.01",
                                  normalized_name="重建导入物料", normalized_spec="qa-000", normalized_brand=""))
        self.session.commit()
        with (patch("app.main.rebuild_database", return_value=object()),
              patch("app.main.import_batch_to_dict", return_value={}),
              patch("app.main.synchronize_all_material_dependencies", return_value={})):
            rebuild(self.session)
        row = self.client.get("/api/public/drawings", params={"query": "1.DEMO.M.6.1.01.9999", "compact": 1}).json()
        self.assertEqual(len(row), 1)
        self.assertEqual(row[0]["material_code"], "1.DEMO.M.6.1.01.9999")


if __name__ == "__main__":
    unittest.main()
