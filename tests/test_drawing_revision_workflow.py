from __future__ import annotations

import hashlib
import asyncio
from contextlib import closing
from datetime import datetime
import io
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch
from urllib.parse import unquote
import zipfile
import subprocess

from fastapi.testclient import TestClient
from fastapi import UploadFile
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app.database import Base, get_session
from app.main import app
from app.models import Drawing, DrawingAuditLog, DrawingFile, Material
from app.drawing_import import _seven_zip_path
from app.drawing_preview import prepare_drawing_release_pdf
from test_drawing_content_compare import make_pdf


class DrawingRevisionWorkflowTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(dir=Path(__file__).resolve().parents[1] / "data")
        root = Path(self.temp.name)
        self.patches = [
            patch("app.main.DRAWING_STORAGE_DIR", root / "files"),
            patch("app.main.DRAWING_EXPORT_DIR", root / "exports"),
            patch("app.main.DRAWING_UPLOAD_DIR", root / "uploads", create=True),
            patch.dict("os.environ", {
                "DRAWING_PREVIEW_FONT_DIR": str(root / "fonts"),
                "DRAWING_PREVIEW_CACHE_DIR": str(root / "preview-cache"),
                "DRAWING_RELEASE_PDF_DIR": str(root / "releases"),
                "DRAWING_PDF_ORIGINALS_DIR": str(root / "originals"),
            }),
        ]
        for item in self.patches:
            item.start()
        self.db = root / "test.db"
        self.engine = create_engine(f"sqlite:///{self.db}", connect_args={"check_same_thread": False})
        Base.metadata.create_all(self.engine)
        self.session = sessionmaker(bind=self.engine, autoflush=False)()
        app.dependency_overrides[get_session] = lambda: self.session
        self.client = TestClient(app)

    def tearDown(self):
        app.dependency_overrides.clear()
        self.session.close()
        self.engine.dispose()
        for item in reversed(self.patches):
            item.stop()
        self.temp.cleanup()

    def preview(self, files, **data):
        response = self.client.post("/api/drawings/import/preview", files=[("files", (name, content)) for name, content in files], data=data)
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def confirm(self, preview, decisions=None):
        response = self.client.post("/api/drawings/import/confirm", json={"token": preview["token"], "decisions": decisions or {}})
        self.assertEqual(response.status_code, 200, response.text)
        return response.json()

    def effective(self, number):
        response = self.client.post("/api/drawings/batch", json={"drawing_nos": [number], "action": "effective"})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["count"], 1, response.text)

    def two_revisions(self, *, activate_latest=False):
        number = "DEMO-MECH-91-1797A"
        self.confirm(self.preview([(f"{number}.pdf", make_pdf("Old PDF", "")), (f"{number}.step", b"ISO OLD")]))
        self.effective(number)
        self.confirm(self.preview([(f"{number}.pdf", make_pdf("New PDF", "")), (f"{number}.dwg", b"NEW DWG")]))
        if activate_latest:
            self.effective(number)
        return number

    def test_rollback_latest_active_revision_restores_the_whole_published_version(self):
        number = self.two_revisions(activate_latest=True)
        admin = f"/api/drawings/{number}"
        public = f"/api/public/drawings/{number}"
        before = self.client.get(admin).json()
        action = before["revision_rollback"]
        self.assertEqual(action, {"remove_revision": "002", "remove_status": "已生效", "restore_revision": "001"})
        self.assertEqual(self.client.post(admin + "/rollback-revision", json=action,
                                         headers={"host": "testserver:8766"}).status_code, 403)
        response = self.client.post(admin + "/rollback-revision", json=action)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["effective_revision"], "001")
        public_files = self.client.get(public).json()["files"]
        self.assertEqual({(row["revision"], row["file_type"]) for row in public_files},
                         {("001", "pdf"), ("001", "step")})
        for row in before["files"]:
            if row["revision"] == "002":
                self.assertEqual(self.client.get(row["download_url"]).status_code, 404)
                saved = self.session.get(DrawingFile, row["id"])
                self.assertIsNotNone(saved.deleted_at)
                self.assertFalse(saved.is_current)
                path = Path(__file__).resolve().parents[1] / saved.storage_path
                self.assertIn("版本回收站", path.parts)
                self.assertEqual(hashlib.sha256(path.read_bytes()).hexdigest(), row["sha256"])
        self.assertEqual(self.client.post(admin + "/rollback-revision", json=action).status_code, 409)

    def test_material_preview_links_follow_active_revision_even_from_an_open_search(self):
        number = self.two_revisions(activate_latest=True)
        self.session.add(Material(code="PART-001", name="Support", spec=number, category_prefix="PART",
                                  normalized_name="support", normalized_spec=number.lower(), normalized_brand=""))
        self.session.commit()
        admin = f"/api/drawings/{number}"
        share = {"host": "testserver:8766"}
        search = "/api/materials?query=PART-001&page=1&compact=1"
        old_link = self.client.get(search, headers=share).json()["rows"][0]["drawing_preview_url"]
        old_pdf = self.client.get(old_link, headers=share)
        action = self.client.get(admin).json()["revision_rollback"]
        restored = self.client.post(admin + "/rollback-revision", json=action)
        self.assertEqual(restored.status_code, 200, restored.text)

        new_link = self.client.get(search, headers=share).json()["rows"][0]["drawing_preview_url"]
        self.assertNotEqual(old_link, new_link)
        restored_pdf = self.client.get(new_link, headers=share)
        self.assertEqual(restored_pdf.status_code, 200)
        self.assertNotEqual(old_pdf.content, restored_pdf.content)
        self.assertIn("no-store", old_pdf.headers.get("cache-control", ""))
        self.assertIn("no-store", restored_pdf.headers.get("cache-control", ""))
        stale_link = self.client.get(old_link, headers=share | {"if-none-match": old_pdf.headers["etag"]})
        self.assertEqual(stale_link.status_code, 200)
        self.assertEqual(stale_link.content, restored_pdf.content)
        public = self.client.get(f"/api/public/drawings/{number}", headers=share).json()
        file_preview = next(item["preview_url"] for item in public["files"] if item["file_type"] == "pdf")
        self.assertIn("no-store", self.client.get(file_preview, headers=share).headers.get("cache-control", ""))
        staged = self.preview([(f"{number}.pdf", make_pdf("Corrected PDF", ""))])
        self.assertEqual(staged["items"][0]["revision"], "003")
        self.assertEqual(self.session.query(DrawingAuditLog).filter_by(action_type="降版并删除新版").count(), 1)

    def test_withdrawing_pending_revision_preserves_current_public_release(self):
        number = self.two_revisions()
        admin = f"/api/drawings/{number}"
        public = f"/api/public/drawings/{number}"
        before = self.client.get(public).json()["files"]
        action = self.client.get(admin).json()["revision_rollback"]
        self.assertEqual(action["remove_status"], "待生效")
        response = self.client.post(admin + "/rollback-revision", json=action)
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["pending_revision"], "")
        self.assertEqual(self.client.get(public).json()["files"], before)

    def test_damaged_previous_file_prevents_any_rollback_changes(self):
        number = self.two_revisions(activate_latest=True)
        admin = f"/api/drawings/{number}"
        before = self.client.get(admin).json()
        step = self.session.scalar(select(DrawingFile).where(DrawingFile.revision == "001", DrawingFile.file_type == "step"))
        (Path(__file__).resolve().parents[1] / step.storage_path).write_bytes(b"tampered")
        response = self.client.post(admin + "/rollback-revision", json=before["revision_rollback"])
        self.assertEqual(response.status_code, 409)
        self.assertEqual(self.client.get(admin).json(), before)

    def test_failed_commit_restores_original_paths_and_versions(self):
        number = self.two_revisions(activate_latest=True)
        admin = f"/api/drawings/{number}"
        before = self.client.get(admin).json()
        root = Path(self.temp.name) / "files"
        files = {path.relative_to(root) for path in root.rglob("*") if path.is_file()}
        with patch.object(self.session, "commit", side_effect=RuntimeError("test commit failure")):
            response = TestClient(app, raise_server_exceptions=False).post(admin + "/rollback-revision", json=before["revision_rollback"])
        self.assertEqual(response.status_code, 500)
        self.assertEqual({path.relative_to(root) for path in root.rglob("*") if path.is_file()}, files)
        self.assertEqual(self.client.get(admin).json(), before)

    def test_single_and_batch_prepare_pdfs_without_holding_a_sqlite_writer(self):
        numbers = ("DEMO-MECH-91-1790A", "DEMO-MECH-91-1791A", "DEMO-MECH-91-1792A")
        self.confirm(self.preview([(f"{number}.pdf", make_pdf(number, "")) for number in numbers]))
        prepared = []

        def prepare(source, digest, data):
            with closing(sqlite3.connect(self.db, timeout=0)) as writer:
                try:
                    writer.execute("BEGIN IMMEDIATE")
                except sqlite3.OperationalError as exc:
                    self.fail(f"PDF preparation held the SQLite write lock: {exc}")
            prepared.append(digest)
            return prepare_drawing_release_pdf(source, digest, data)

        with patch("app.main.prepare_drawing_release_pdf", side_effect=prepare):
            single = self.client.post(f"/api/drawings/{numbers[0]}/approve", json={})
            batch = self.client.post("/api/drawings/batch", json={"drawing_nos": numbers[1:], "action": "effective"})
        self.assertEqual(single.status_code, 200, single.text)
        self.assertEqual(single.json()["status"], "已生效")
        self.assertEqual(batch.status_code, 200, batch.text)
        self.assertEqual(batch.json()["count"], 2, batch.text)
        self.assertEqual(len(set(prepared)), 3)

    def test_single_approval_revalidates_latest_revision_files_and_bytes_after_preparation(self):
        project = Path(__file__).resolve().parents[1]
        for index, change in enumerate(("revision", "file_set", "stored_digest", "bytes")):
            with self.subTest(change=change):
                number = f"DEMO-MECH-91-178{index}A"
                self.confirm(self.preview([(f"{number}.pdf", make_pdf(number, ""))]))
                drawing = self.session.scalar(select(Drawing).where(Drawing.drawing_no == number))
                drawing_id = drawing.id
                item = self.session.scalar(select(DrawingFile).where(DrawingFile.drawing_id == drawing_id))
                original = project / item.storage_path
                audit_count = self.session.query(DrawingAuditLog).count()
                self.session.rollback()

                def prepare(source, digest, data):
                    release = prepare_drawing_release_pdf(source, digest, data)
                    if change == "bytes":
                        content = original.read_bytes()
                        original.write_bytes(content[:-1] + b"!")
                    else:
                        with closing(sqlite3.connect(self.db, timeout=0)) as writer, writer:
                            if change == "revision":
                                writer.execute("UPDATE drawing_files SET revision='002' WHERE drawing_id=?", (drawing_id,))
                            elif change == "file_set":
                                writer.execute("UPDATE drawing_files SET deleted_at=CURRENT_TIMESTAMP WHERE drawing_id=?", (drawing_id,))
                            else:
                                writer.execute("UPDATE drawing_files SET sha256=? WHERE drawing_id=?", ("0" * 64, drawing_id))
                    return release

                with patch("app.main.prepare_drawing_release_pdf", side_effect=prepare):
                    response = self.client.post(f"/api/drawings/{number}/approve", json={"note": "QA"})
                self.assertEqual(response.status_code, 409, response.text)
                self.session.refresh(drawing)
                self.assertEqual(drawing.status, "待生效")
                self.assertNotIn("QA", drawing.remark)
                self.assertTrue(original.is_file())
                self.assertEqual(self.session.query(DrawingAuditLog).count(), audit_count)

    def test_batch_revalidation_rejects_changed_drawing_without_blocking_another(self):
        numbers = ("DEMO-MECH-91-1784A", "DEMO-MECH-91-1785A")
        self.confirm(self.preview([(f"{number}.pdf", make_pdf(number, "")) for number in numbers]))
        first, second = self.session.scalars(select(DrawingFile).order_by(DrawingFile.id)).all()
        project = Path(__file__).resolve().parents[1]
        original = project / first.storage_path

        def prepare(source, digest, data):
            release = prepare_drawing_release_pdf(source, digest, data)
            if source.stem == Path(second.original_filename).stem:
                original.write_bytes(b"changed after the first preparation")
            return release

        with patch("app.main.prepare_drawing_release_pdf", side_effect=prepare):
            response = self.client.post("/api/drawings/batch", json={"drawing_nos": numbers, "action": "effective"})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["count"], 1, response.text)
        self.assertEqual([entry["drawing_no"] for entry in response.json()["failed"]], [numbers[0]])
        self.session.refresh(first)
        self.session.refresh(second)
        self.assertEqual(first.status, "待生效")
        self.assertEqual(second.status, "已生效")
        self.assertEqual(original.read_bytes(), b"changed after the first preparation")

    def test_confirm_records_pdf_as_stored_and_approval_still_rejects_later_tampering(self):
        import pymupdf

        numbers = ("DEMO-MECH-91-1798A", "DEMO-MECH-91-1799A")
        with pymupdf.open() as pdf:
            pdf.new_page().insert_text((30, 50), "Dimension 10.50")
            uploaded = pdf.tobytes()
            pdf.set_metadata({"producer": "Storage metadata"})
            persisted = pdf.tobytes()
        preview = self.preview([(number + ".pdf", uploaded) for number in numbers])
        write = Path.write_bytes

        def write_pdf(path, data):
            if "files" in path.parts and path.suffix.lower() == ".pdf" and data == uploaded:
                data = persisted
            return write(path, data)

        with patch.object(Path, "write_bytes", write_pdf):
            self.confirm(preview)
        files = self.session.scalars(select(DrawingFile).order_by(DrawingFile.id)).all()
        for item in files:
            self.assertEqual(item.sha256, hashlib.sha256(persisted).hexdigest())
            self.assertEqual(item.file_size, len(persisted))
        self.effective(numbers[0])
        altered = Path(__file__).resolve().parents[1] / files[1].storage_path
        altered.write_bytes(uploaded)
        self.assertEqual(self.client.post(f"/api/drawings/{numbers[1]}/approve", json={}).status_code, 409)
        self.session.refresh(files[1])
        self.assertEqual(files[1].status, "待生效")

    def test_upload_stages_previous_file_before_reading_next_file(self):
        from app.main import import_drawing_files

        staging = Path(self.temp.name) / "uploads"
        observed = []
        test_case = self

        class CheckedStream(io.BytesIO):
            def read(self, size=-1):
                observed.append(len(list(staging.rglob("*.pdf"))))
                if len(observed) == 2:
                    test_case.assertEqual(observed[-1], 1, "Previous upload should already be staged")
                return super().read(size)

        streams = [CheckedStream(b"first"), CheckedStream(b"second")]
        uploads = [UploadFile(filename=f"DEMO-MECH-91-179{index}A.pdf", file=stream)
                   for index, stream in enumerate(streams)]
        try:
            result = asyncio.run(import_drawing_files(files=uploads, operator="QA", drawing_no="", session=self.session))
            self.assertEqual(observed, [0, 1])
            self.assertEqual([item["status"] for item in result["items"]], ["新增", "新增"])
            self.assertEqual(self.session.query(DrawingFile).count(), 0)
        finally:
            for stream in streams:
                stream.close()

    def test_upload_still_enforces_expanded_byte_safeguard(self):
        with patch("app.drawing_uploads.MAX_EXPANDED_BYTES", 7):
            response = self.client.post("/api/drawings/import/preview", files=[
                ("files", ("DEMO-MECH-91-1792A.pdf", b"first")),
                ("files", ("DEMO-MECH-91-1793A.pdf", b"second")),
            ])
        self.assertEqual(response.status_code, 400, response.text)
        self.assertIn("分批导入", response.json()["detail"])
        self.assertEqual(self.session.query(DrawingFile).count(), 0)

    def test_packaging_archive_previews_then_imports_and_skips_duplicates(self):
        package = io.BytesIO()
        with zipfile.ZipFile(package, "w") as archive:
            for index in range(1, 7):
                archive.writestr(f"包装/DEMO-PKG-01-{index:04d}A 减震件.pdf", f"%PDF packaging {index}".encode())
        upload = [("包装.zip", package.getvalue())]
        preview = self.preview(upload)
        self.assertEqual(preview["scanned_files"], 6)
        self.assertEqual([item["drawing_no"] for item in preview["items"]],
                         [f"DEMO-PKG-01-{index:04d}A" for index in range(1, 7)])
        self.assertTrue(all(item["status"] == "新增" and item["revision"] == "001" for item in preview["items"]))
        self.assertEqual(self.session.query(Drawing).count(), 0)
        self.assertEqual(self.confirm(preview)["imported_files"], 6)
        self.assertTrue(all(item.status == "待生效" for item in self.session.scalars(select(Drawing))))
        duplicate = self.preview(upload)
        self.assertTrue(all(item["status"] == "重复" for item in duplicate["items"]))
        self.assertEqual(self.confirm(duplicate)["duplicate_files"], 6)
        self.assertEqual(self.session.query(DrawingFile).count(), 6)

    def test_revision_lifecycle_times_are_recorded_once_and_preserved(self):
        number = "DEMO-MECH-91-1801A"
        self.confirm(self.preview([(f"{number}.pdf", make_pdf("Old PDF", "")), (f"{number}.step", b"old STEP")]))
        initial = self.client.get(f"/api/drawings/{number}").json()["files"]
        self.assertTrue(all(item["uploaded_at"] and not item["effective_at"] and not item["voided_at"] for item in initial))
        first_time = datetime(2026, 10, 22, 12, 0)
        with patch("app.main.network_beijing_now", return_value=first_time):
            self.effective(number)
        with patch("app.main.network_beijing_now", return_value=datetime(2026, 10, 22, 12, 1)):
            self.effective(number)
        old_files = self.client.get(f"/api/drawings/{number}").json()["files"]
        self.assertTrue(all(item["effective_at"] == first_time.isoformat() and not item["voided_at"] for item in old_files))
        self.confirm(self.preview([(f"{number}.pdf", make_pdf("New PDF", ""))]))
        pending = self.client.get(f"/api/drawings/{number}").json()["files"]
        self.assertTrue(all(not item["effective_at"] and not item["voided_at"] for item in pending if item["revision"] == "002"))
        next_time = datetime(2026, 10, 22, 12, 2)
        with patch("app.main.network_beijing_now", return_value=next_time):
            self.effective(number)
        files = self.client.get(f"/api/drawings/{number}").json()["files"]
        for item in files:
            self.assertEqual(item["effective_at"], (first_time if item["revision"] == "001" else next_time).isoformat())
            self.assertEqual(item["voided_at"], next_time.isoformat() if item["revision"] == "001" else "")
        void_time = datetime(2026, 10, 22, 12, 3)
        for moment in (void_time, datetime(2026, 10, 22, 12, 4)):
            with patch("app.main.network_beijing_now", return_value=moment):
                response = self.client.post("/api/drawings/batch", json={"drawing_nos": [number], "action": "void"})
                self.assertEqual(response.status_code, 200, response.text)
        files = self.client.get(f"/api/drawings/{number}").json()["files"]
        self.assertTrue(all(item["voided_at"] == (next_time if item["revision"] == "001" else void_time).isoformat() for item in files))

    def test_edit_without_removed_fields_preserves_existing_metadata(self):
        number = "DEMO-MECH-91-1802A"
        response = self.client.post("/api/drawings", json={"drawing_no": number, "material": "Al", "surface_treatment": "Anodized", "remark": "Original"})
        self.assertEqual(response.status_code, 200, response.text)
        response = self.client.put(f"/api/drawings/{number}", json={"name_cn": "New name", "name_en": "Part", "category": "机加"})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual([response.json()[field] for field in ("material", "surface_treatment", "remark")], ["Al", "Anodized", "Original"])

    def test_legacy_time_columns_migrate_without_inventing_dates(self):
        from sqlalchemy import text
        from app.database import ensure_schema_columns
        legacy = create_engine("sqlite://")
        try:
            with legacy.begin() as connection:
                connection.execute(text("CREATE TABLE drawing_files (id INTEGER PRIMARY KEY, status VARCHAR(40))"))
                connection.execute(text("INSERT INTO drawing_files (id, status) VALUES (1, '已作废')"))
            with patch("app.database.engine", legacy):
                ensure_schema_columns()
                ensure_schema_columns()
            with legacy.connect() as connection:
                row = connection.execute(text("SELECT effective_at, voided_at FROM drawing_files WHERE id=1")).one()
                self.assertEqual(tuple(row), (None, None))
        finally:
            legacy.dispose()

    def test_preview_does_not_write_and_duplicate_confirmation_skips(self):
        files = [("DEMO-MECH-91-1701A 支架.pdf", b"%PDF first")]
        preview = self.preview(files)
        self.assertEqual(self.session.query(Drawing).count(), 0)
        self.assertEqual(preview["items"][0]["status"], "新增")
        self.confirm(preview)
        duplicate = self.preview(files)
        self.assertEqual(duplicate["items"][0]["status"], "重复")
        result = self.confirm(duplicate)
        self.assertEqual(result["duplicate_files"], 1)
        self.assertEqual(self.session.query(DrawingFile).count(), 1)
        replay = self.client.post("/api/drawings/import/confirm", json={"token": duplicate["token"]})
        self.assertEqual(replay.status_code, 409)

    def test_changed_file_advances_revision_old_remains_public_until_new_effective(self):
        number = "DEMO-MECH-91-1702A"
        old_pdf = make_pdf("Old PDF", "")
        original = [(f"{number} 支架.pdf", old_pdf), (f"{number} 支架.step", b"ISO OLD")]
        self.confirm(self.preview(original))
        self.effective(number)
        old_public = self.client.get(f"/api/public/drawings/{number}").json()
        old_id = next(item["id"] for item in old_public["files"] if item["file_type"] == "pdf")
        changed = self.preview([(f"{number} 支架.pdf", make_pdf("New PDF", ""))])
        self.assertEqual(changed["items"][0]["status"], "升版")
        self.assertEqual(changed["items"][0]["revision"], "002")
        self.confirm(changed)
        before = self.client.get(f"/api/public/drawings/{number}").json()
        self.assertEqual(before["current_revision"], "001")
        self.assertTrue(all(item["revision"] == "001" for item in before["files"]))
        admin = self.client.get(f"/api/drawings/{number}").json()
        pending = [item for item in admin["files"] if item["revision"] == "002"]
        self.assertEqual({item["file_type"] for item in pending}, {"pdf"})
        self.assertTrue(all(item["status"] == "待生效" for item in pending))
        pending_id = next(item["id"] for item in pending if item["file_type"] == "pdf")
        self.assertEqual(self.client.get(f"/api/public/drawings/{number}/files/{pending_id}/download").status_code, 404)
        self.assertEqual(self.client.get(f"/api/public/drawings/{number}/preview").content, old_pdf)
        self.effective(number)
        after = self.client.get(f"/api/public/drawings/{number}").json()
        self.assertEqual(after["current_revision"], "002")
        self.assertTrue(all(item["revision"] == "002" for item in after["files"]))
        self.assertEqual(self.client.get(f"/api/public/drawings/{number}/files/{old_id}/download").status_code, 404)
        records = self.session.scalars(select(DrawingFile)).all()
        for item in records:
            self.assertEqual(item.status, "已作废" if item.revision == "001" else "已生效")
            self.assertIn(item.status, item.storage_path)
            self.assertTrue(Path(item.storage_path).is_absolute() is False)
            self.assertEqual(hashlib.sha256((Path(__file__).resolve().parents[1] / item.storage_path).read_bytes()).hexdigest(), item.sha256)

    def test_batch_revision_is_shared_and_same_format_conflict_is_not_overwritten(self):
        number = "DEMO-OPT-93-1703A"
        self.confirm(self.preview([(f"{number}.pdf", b"first")]))
        preview = self.preview([(f"{number}.pdf", b"second"), (f"{number}.step", b"step")])
        self.assertEqual({item["revision"] for item in preview["items"]}, {"002"})
        self.confirm(preview)
        conflict = self.preview([(f"{number} x.pdf", b"third"), (f"{number} y.pdf", b"fourth")])
        self.assertTrue(all(item["status"] == "冲突" for item in conflict["items"]))
        count = self.session.query(DrawingFile).count()
        response = self.client.post("/api/drawings/import/confirm", json={"token": conflict["token"]})
        self.assertEqual(response.status_code, 400, response.text)
        self.assertEqual(self.session.query(DrawingFile).count(), count)

    def test_same_batch_same_format_conflict_offers_per_file_keep_or_skip(self):
        number = "DEMO-MECH-91-1706A"
        preview = self.preview([(f"{number} old.pdf", b"first"), (f"{number} new.pdf", b"second")])
        self.assertTrue(all(item["status"] == "冲突" for item in preview["items"]))
        self.assertTrue(all(item["requires_decision"] for item in preview["items"]))
        self.assertTrue(all(item["decision_mode"] == "batch_conflict" for item in preview["items"]))

    def test_archive_conflicts_keep_one_per_format_and_import_other_formats(self):
        number = "DEMO-SHEET-92-1707A"
        package = io.BytesIO()
        with zipfile.ZipFile(package, "w") as archive:
            archive.writestr(f"旧/{number}.pdf", b"old pdf")
            archive.writestr(f"新/{number}.pdf", b"new pdf")
            archive.writestr(f"旧/{number}.step", b"old step")
            archive.writestr(f"新/{number}.step", b"new step")
            archive.writestr(f"{number}.dwg", b"dwg")
        preview = self.preview([("图纸.zip", package.getvalue())])
        self.assertEqual(sum(item["status"] == "冲突" for item in preview["items"]), 4)
        decisions = {item["row_id"]: ("keep" if "新/" in item["filename"].replace("\\", "/") else "skip")
                     for item in preview["items"] if item.get("decision_mode") == "batch_conflict"}
        result = self.confirm(preview, decisions)
        self.assertEqual(result["imported_files"], 3)
        self.assertEqual(result["skipped_files"], 2)
        self.assertEqual(result["failed_files"], 0)
        records = self.session.scalars(select(DrawingFile)).all()
        self.assertEqual({(item.revision, item.file_type) for item in records},
                         {("001", "pdf"), ("001", "step"), ("001", "dwg")})
        content = {item.file_type: (Path(__file__).resolve().parents[1] / item.storage_path).read_bytes() for item in records}
        self.assertEqual(content, {"pdf": b"new pdf", "step": b"new step", "dwg": b"dwg"})

    def test_conflict_rejects_two_kept_files_then_allows_retry_or_skip_all(self):
        number = "DEMO-MECH-91-1708A"
        preview = self.preview([(f"{number} a.pdf", b"a"), (f"{number} b.pdf", b"b")])
        decisions = {item["row_id"]: "keep" for item in preview["items"]}
        response = self.client.post("/api/drawings/import/confirm", json={"token": preview["token"], "decisions": decisions})
        self.assertEqual(response.status_code, 400, response.text)
        self.assertIn("只能保留一份", response.json()["detail"])
        self.assertEqual(self.session.query(Drawing).count(), 0)
        result = self.confirm(preview, {row_id: "skip" for row_id in decisions})
        self.assertEqual(result["imported_files"], 0)
        self.assertEqual(result["skipped_files"], 2)
        self.assertEqual(self.session.query(Drawing).count(), 0)

    def test_same_batch_byte_identical_files_still_auto_skip_duplicates(self):
        number = "DEMO-MECH-91-1710A"
        preview = self.preview([(f"{number} a.pdf", b"same"), (f"{number} b.pdf", b"same")])
        self.assertEqual([item["status"] for item in preview["items"]], ["新增", "重复"])
        self.assertTrue(preview["items"][1]["batch_duplicate"])
        result = self.confirm(preview)
        self.assertEqual(result["imported_files"], 1)
        self.assertEqual(result["duplicate_files"], 1)
        self.assertEqual(self.session.query(DrawingFile).count(), 1)

    def test_duplicate_suggestion_can_be_manually_changed_to_upgrade(self):
        number = "DEMO-MECH-91-1711A"
        files = [(f"{number}.pdf", b"same")]
        self.confirm(self.preview(files))
        duplicate = self.preview(files)
        response = self.client.post("/api/drawings/import/confirm", json={"token": duplicate["token"], "decisions": {"0": "keep"}})
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["items"][0]["status"], "升版")
        self.assertEqual(self.session.query(DrawingFile).count(), 2)

    def test_manual_new_and_upgrade_override_opposite_suggestions(self):
        number = "DEMO-MECH-91-1720A"
        self.confirm(self.preview([(f"{number}.pdf", b"original")]))
        preview = self.preview([(f"{number}.pdf", b"changed"), ("DEMO-MECH-91-1721A.pdf", b"new")])
        self.assertEqual([item["import_status"] for item in preview["items"]], ["升版", "新增"])
        result = self.confirm(preview, {"0": "new", "1": "upgrade"})
        self.assertEqual([item["status"] for item in result["items"]], ["新增", "升版"])
        self.assertEqual([item["decision"] for item in result["items"]], ["new", "upgrade"])
        self.assertEqual(result["imported_files"], 2)
        self.assertEqual(self.session.query(Drawing).count(), 2)
        files = self.session.scalars(select(DrawingFile).order_by(DrawingFile.id)).all()
        self.assertEqual([item.revision for item in files], ["001", "002", "001"])

    def test_manual_skip_overrides_new_and_upgrade_suggestions(self):
        number = "DEMO-MECH-91-1712A"
        self.confirm(self.preview([(f"{number}.pdf", b"old")]))
        preview = self.preview([(f"{number}.pdf", b"changed"), ("DEMO-MECH-91-1713A.pdf", b"new")])
        self.assertEqual([item["status"] for item in preview["items"]], ["升版", "新增"])
        self.assertEqual([item["import_status"] for item in preview["items"]], ["升版", "新增"])
        result = self.confirm(preview, {"0": "skip", "1": "skip"})
        self.assertEqual(result["skipped_files"], 2)
        self.assertEqual(result["imported_files"], 0)
        self.assertEqual(self.session.query(Drawing).count(), 1)
        self.assertEqual(self.session.query(DrawingFile).count(), 1)

    def test_manual_keep_can_choose_later_identical_batch_file(self):
        number = "DEMO-MECH-91-1714A"
        preview = self.preview([(f"{number} first.pdf", b"same"), (f"{number} second.pdf", b"same")])
        self.assertEqual([item["status"] for item in preview["items"]], ["新增", "重复"])
        result = self.confirm(preview, {"0": "skip", "1": "keep"})
        self.assertEqual([item["status"] for item in result["items"]], ["跳过", "新增"])
        self.assertEqual(self.session.query(DrawingFile).one().original_filename, f"{number} second.pdf")

    def test_unreadable_row_can_be_skipped_but_cannot_be_forced_into_library(self):
        preview = self.preview([("unknown-file.pdf", b"unrecognized drawing number")])
        response = self.client.post("/api/drawings/import/confirm", json={"token": preview["token"], "decisions": {"0": "keep"}})
        self.assertEqual(response.status_code, 400, response.text)
        result = self.confirm(preview, {"0": "skip"})
        self.assertEqual(result["skipped_files"], 1)
        self.assertEqual(self.session.query(DrawingFile).count(), 0)

    def test_selected_conflict_file_upgrades_without_overwriting_old_revision(self):
        number = "DEMO-MECH-91-1709A"
        original = make_pdf("Original", "")
        self.confirm(self.preview([(f"{number}.pdf", original)]))
        self.effective(number)
        preview = self.preview([(f"{number} a.pdf", b"a"), (f"{number} b.pdf", b"b"), (f"{number}.step", b"step")])
        result = self.confirm(preview, {"0": "skip", "1": "keep"})
        self.assertEqual(result["imported_files"], 2)
        records = self.session.scalars(select(DrawingFile).order_by(DrawingFile.id)).all()
        self.assertEqual([(item.revision, item.file_type, item.status) for item in records],
                         [("001", "pdf", "已生效"), ("002", "pdf", "待生效"), ("002", "step", "待生效")])
        self.assertEqual((Path(__file__).resolve().parents[1] / records[0].storage_path).read_bytes(), original)

    def test_zip_import_and_unsafe_archive_rejected(self):
        package = io.BytesIO()
        with zipfile.ZipFile(package, "w") as archive:
            archive.writestr("子目录/DEMO-SHEET-92-1704A 支架.pdf", b"%PDF zip")
            archive.writestr("子目录/DEMO-SHEET-92-1704A 支架.dwg", b"DWG zip")
        preview = self.preview([("图纸.zip", package.getvalue())])
        self.assertEqual(len(preview["items"]), 2)
        self.assertEqual(self.confirm(preview)["imported_files"], 2)
        bad = io.BytesIO()
        with zipfile.ZipFile(bad, "w") as archive:
            archive.writestr("../escape.pdf", b"bad")
        preview = self.preview([("危险.zip", bad.getvalue())])
        self.assertTrue(all(item["status"] == "导入失败" for item in preview["items"]))
        self.assertIn("越界", preview["items"][0]["note"])

    def test_preview_detects_library_change_before_confirm(self):
        files = [("DEMO-MECH-91-1705A.pdf", b"first")]
        preview = self.preview(files)
        self.confirm(self.preview(files))
        response = self.client.post("/api/drawings/import/confirm", json={"token": preview["token"]})
        self.assertEqual(response.status_code, 409, response.text)
        self.assertEqual(self.session.query(DrawingFile).count(), 1)

    def test_download_formats_and_minute_names(self):
        number = "DEMO-MECH-91-1706A"
        self.confirm(self.preview([(f"{number}.pdf", b"first"), (f"{number}.step", b"step")]))
        self.confirm(self.preview([(f"{number}.pdf", b"second")]))
        for action, label, types in [("download", "PDF图纸", {".pdf"}), ("package", "全部图纸", {".pdf"})]:
            response = self.client.post("/api/drawings/batch", json={"drawing_nos": [number], "action": action})
            self.assertEqual(response.status_code, 200, response.text if response.status_code != 200 else "")
            name = unquote(response.headers["content-disposition"].split("UTF-8''")[1])
            self.assertRegex(name, rf"^{label}-\d{{8}}-\d{{4}}\.zip$")
            with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
                self.assertEqual({Path(path).suffix for path in archive.namelist()}, types)
                self.assertTrue(all("/002/" in path for path in archive.namelist()))
                self.assertIsNone(archive.testzip())

    def test_explicit_upload_revision_never_overwrites_or_duplicates_content(self):
        number = "DEMO-MECH-91-1707A"
        self.client.post("/api/drawings", json={"drawing_no": number})
        for content in [b"old", b"new", b"new"]:
            response = self.client.post(f"/api/drawings/{number}/files", files={"file": ("part.pdf", content)}, data={"revision": "001"})
            self.assertEqual(response.status_code, 200, response.text)
        records = self.session.scalars(select(DrawingFile).order_by(DrawingFile.id)).all()
        self.assertEqual([item.revision for item in records], ["001", "002"])
        self.assertEqual(len({item.storage_path for item in records}), 2)

    def test_7z_archive_is_actually_extracted(self):
        seven_zip = _seven_zip_path()
        if not seven_zip:
            self.skipTest("7-Zip unavailable")
        root = Path(self.temp.name)
        part = root / "DEMO-MECH-91-1708A 测试.pdf"
        part.write_bytes(b"%PDF 7z")
        archive = root / "测试.7z"
        result = subprocess.run([seven_zip, "a", "-t7z", str(archive), str(part)], capture_output=True,
                                creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
        self.assertEqual(result.returncode, 0)
        preview = self.preview([(archive.name, archive.read_bytes())])
        self.assertEqual(len(preview["items"]), 1)
        self.assertEqual(preview["items"][0]["status"], "新增")
        self.assertEqual(self.confirm(preview)["imported_files"], 1)

    def test_repeated_startup_preserves_version_states_and_files(self):
        from app.main import ensure_drawing_storage_layout
        number = "DEMO-MECH-91-1709A"
        self.confirm(self.preview([(f"{number}.pdf", make_pdf("Old PDF", ""))]))
        self.effective(number)
        self.confirm(self.preview([(f"{number}.pdf", make_pdf("New PDF", ""))]))
        before = [(item.id, item.revision, item.status, item.storage_path) for item in self.session.scalars(select(DrawingFile)).all()]
        ensure_drawing_storage_layout(self.session)
        ensure_drawing_storage_layout(self.session)
        after = [(item.id, item.revision, item.status, item.storage_path) for item in self.session.scalars(select(DrawingFile)).all()]
        self.assertEqual(after, before)
        self.effective(number)
        before = [(item.id, item.revision, item.status, item.storage_path) for item in self.session.scalars(select(DrawingFile)).all()]
        ensure_drawing_storage_layout(self.session)
        after = [(item.id, item.revision, item.status, item.storage_path) for item in self.session.scalars(select(DrawingFile)).all()]
        self.assertEqual(after, before)

    def test_failed_confirmation_rolls_back_new_files_and_keeps_old_revision(self):
        import app.main as main
        number = "DEMO-MECH-91-1710A"
        self.confirm(self.preview([(f"{number}.pdf", b"old"), (f"{number}.dwg", b"dwg")]))
        preview = self.preview([(f"{number}.pdf", b"new"), (f"{number}.dwg", b"new dwg")])
        original = main.upsert_drawing_file
        writes = []

        def fail_on_second(*args, **kwargs):
            writes.append(kwargs["file_type"])
            if len(writes) == 2:
                raise OSError("simulated disk error")
            return original(*args, **kwargs)

        with patch("app.main.upsert_drawing_file", side_effect=fail_on_second):
            with self.assertRaises(OSError):
                self.client.post("/api/drawings/import/confirm", json={"token": preview["token"]})
        self.assertEqual(self.session.query(DrawingFile).count(), 2)
        self.assertFalse(any((Path(self.temp.name) / "files").rglob("002")))
        self.assertEqual(self.session.scalar(select(Drawing)).current_revision, "001")
        self.confirm(preview)

    def test_missing_new_file_cannot_be_activated(self):
        number = "DEMO-MECH-91-1711A"
        self.confirm(self.preview([(f"{number}.pdf", make_pdf("Old PDF", ""))]))
        self.effective(number)
        self.confirm(self.preview([(f"{number}.pdf", b"new")]))
        new_file = self.session.scalar(select(DrawingFile).where(DrawingFile.revision == "002"))
        (Path(__file__).resolve().parents[1] / new_file.storage_path).unlink()
        response = self.client.post("/api/drawings/batch", json={"drawing_nos": [number], "action": "effective"})
        self.assertEqual(response.status_code, 409, response.text)
        old = self.session.scalar(select(DrawingFile).where(DrawingFile.revision == "001"))
        self.assertEqual(old.status, "已生效")
        self.assertIsNone(new_file.effective_at)
        self.assertIsNone(old.voided_at)

    def test_pdf_download_without_pdf_reports_empty_instead_of_empty_zip(self):
        number = "DEMO-MECH-91-1712A"
        self.confirm(self.preview([(f"{number}.step", b"step")]))
        response = self.client.post("/api/drawings/batch", json={"drawing_nos": [number], "action": "download"})
        self.assertEqual(response.status_code, 400, response.text)
        self.assertIn("PDF", response.json()["detail"])

    def test_legacy_existing_number_is_used_even_without_new_filename_pattern(self):
        number = "OM-0888"
        self.client.post("/api/drawings", json={"drawing_no": number})
        self.client.post(f"/api/drawings/{number}/files", files={"file": (f"{number} 老图.pdf", b"old")})
        preview = self.preview([(f"{number} 老图.pdf", b"old")])
        self.assertEqual(preview["items"][0]["status"], "重复")
        preview = self.preview([(f"{number} 老图.pdf", b"new")])
        self.assertEqual(preview["items"][0]["status"], "升版")
        self.assertEqual(preview["items"][0]["revision"], "002")

    def test_batch_reports_invalid_files_without_blocking_valid_drawings(self):
        numbers = ["DEMO-MECH-91-1713A", "DEMO-MECH-91-1714A", "DEMO-MECH-91-1715A"]
        for number in numbers:
            self.confirm(self.preview([(f"{number}.pdf", make_pdf("Dimension 10.50", ""))]))
        valid, missing, modified = self.session.scalars(select(DrawingFile).order_by(DrawingFile.id)).all()
        project = Path(__file__).resolve().parents[1]
        missing_path = project / missing.storage_path
        modified_path = project / modified.storage_path
        missing_path.unlink()
        changed_pdf = make_pdf("Dimension 20.50", "")
        modified_path.write_bytes(changed_pdf)

        response = self.client.post("/api/drawings/batch", json={"drawing_nos": numbers, "action": "effective"})

        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["count"], 1)
        failures = {item["drawing_no"]: item["detail"] for item in response.json()["failed"]}
        self.assertEqual(set(failures), set(numbers[1:]))
        self.assertIn("文件缺失", failures[numbers[1]])
        self.assertIn("校验值不一致", failures[numbers[2]])
        for item in (valid, missing, modified):
            self.session.refresh(item)
        self.assertEqual(valid.status, "已生效")
        self.assertTrue((project / valid.storage_path).is_file())
        for item in (missing, modified):
            self.assertEqual(item.status, "待生效")
            self.assertIsNone(item.effective_at)
        self.assertEqual(project / missing.storage_path, missing_path)
        self.assertFalse(missing_path.exists())
        self.assertEqual(project / modified.storage_path, modified_path)
        self.assertEqual(modified_path.read_bytes(), changed_pdf)

    def test_batch_destination_collision_restores_earlier_file_moves(self):
        from app.main import drawing_file_target, drawing_group_path

        numbers = ["DEMO-MECH-91-1713A", "DEMO-MECH-91-1714A"]
        original_pdf = make_pdf("Old PDF", "")
        for number in numbers:
            self.confirm(self.preview([(f"{number}.pdf", original_pdf)]))
        files = self.session.scalars(select(DrawingFile).order_by(DrawingFile.id)).all()
        first_path = files[0].storage_path
        second = self.session.get(Drawing, files[1].drawing_id)
        occupied = drawing_file_target(second, files[1], status="已生效", group_path=drawing_group_path(self.session, second))
        occupied.parent.mkdir(parents=True, exist_ok=True)
        occupied.write_bytes(b"existing file")
        release = Path(self.temp.name) / "prepared.pdf"
        release.write_bytes(make_pdf("Old PDF", "Prepared derivative"))

        def prepare(source, digest, data):
            return release if source.stem == Path(files[0].original_filename).stem else source

        with patch("app.main.prepare_drawing_release_pdf", side_effect=prepare):
            response = self.client.post("/api/drawings/batch", json={"drawing_nos": numbers, "action": "effective"})
        self.assertEqual(response.status_code, 409)
        self.assertIn("目标路径已存在", response.json()["detail"])
        self.assertEqual(occupied.read_bytes(), b"existing file")
        self.assertEqual((Path(__file__).resolve().parents[1] / first_path).read_bytes(), original_pdf)
        self.assertEqual(len(list((Path(self.temp.name) / "originals").rglob("*.pdf"))), 1)
        first = self.session.scalar(select(DrawingFile).order_by(DrawingFile.id))
        self.assertEqual(first.status, "待生效")
        self.assertEqual(first.storage_path, first_path)
        self.assertEqual(first.sha256, hashlib.sha256(original_pdf).hexdigest())
        self.assertIsNone(first.effective_at)
        self.assertIsNone(first.voided_at)

    def test_content_match_needs_explicit_review_skip_or_upgrade(self):
        from test_drawing_content_compare import make_pdf
        number = "DEMO-MECH-91-1715A"
        old = make_pdf("Tolerance 0.01", "old author")
        new = make_pdf("Tolerance 0.01", "new author")
        self.confirm(self.preview([(f"{number}.pdf", old), (f"{number}.step", b"old step")]))
        self.effective(number)
        preview = self.preview([(f"{number}.pdf", new)])
        row = preview["items"][0]
        self.assertEqual(row["status"], "内容重复但文件字节不同")
        self.assertTrue(row["requires_decision"])
        missing = self.client.post("/api/drawings/import/confirm", json={"token": preview["token"]})
        self.assertEqual(missing.status_code, 400)
        self.assertEqual(self.session.query(DrawingFile).count(), 2)
        self.assertEqual(self.confirm(preview, {row["row_id"]: "skip"})["imported_files"], 0)
        self.assertEqual(self.session.query(DrawingFile).count(), 2)
        preview = self.preview([(f"{number}.pdf", new)])
        result = self.confirm(preview, {preview["items"][0]["row_id"]: "upgrade"})
        self.assertEqual(result["imported_files"], 1)
        self.effective(number)
        public = self.client.get(f"/api/public/drawings/{number}").json()
        self.assertEqual({(item["revision"], item["file_type"]) for item in public["files"]}, {("002", "pdf")})

    def test_only_explicitly_uploaded_formats_can_share_new_revision(self):
        number = "DEMO-MECH-91-1716A"
        self.confirm(self.preview([(f"{number}.pdf", b"old"), (f"{number}.dwg", b"old dwg"), (f"{number}.step", b"old step")]))
        preview = self.preview([(f"{number}.pdf", b"new"), (f"{number}.dwg", b"old dwg")])
        duplicate = next(item for item in preview["items"] if item["file_type"] == "dwg")
        self.confirm(preview, {duplicate["row_id"]: "upgrade"})
        pending = self.session.scalars(select(DrawingFile).where(DrawingFile.revision == "002")).all()
        self.assertEqual({item.file_type for item in pending}, {"pdf", "dwg"})
        self.assertTrue(all(item.revision == "002" for item in pending))

    def test_modified_staging_invalidates_cached_content_review(self):
        from test_drawing_content_compare import make_pdf
        number = "DEMO-MECH-91-1717A"
        self.confirm(self.preview([(f"{number}.pdf", make_pdf("same", "first"))]))
        preview = self.preview([(f"{number}.pdf", make_pdf("same", "second"))])
        directory = Path(self.temp.name) / "uploads" / preview["token"]
        next(directory.glob("*.pdf")).write_bytes(make_pdf("different dimension", "second"))
        response = self.client.post("/api/drawings/import/confirm", json={"token": preview["token"], "decisions": {"0": "skip"}})
        self.assertEqual(response.status_code, 409)
        self.assertEqual(self.session.query(DrawingFile).count(), 1)

    def test_step_is_archived_without_content_inspection(self):
        for suffix, number in (("STEP", "DEMO-MECH-91-1718A"), ("stp", "DEMO-MECH-91-1719A")):
            with self.subTest(suffix=suffix):
                content = b"ISO-10303-21;\nHEADER;\nENDSEC;\nDATA;\nENDSEC;\nEND-ISO-10303-21;\n"
                filename = f"{number}.{suffix}"
                with patch("app.drawing_compare.fingerprint", side_effect=AssertionError("STEP must not be parsed")):
                    preview = self.preview([(filename, content)])
                    row = preview["items"][0]
                    self.assertEqual(row["status"], "新增")
                    self.assertEqual(row["file_type"], "step")
                    self.assertEqual(row["comparison"]["result"], "未进行内容比对")
                    self.assertEqual(self.confirm(preview)["imported_files"], 1)
                    duplicate = self.preview([(filename, content)])
                    self.assertEqual(duplicate["items"][0]["status"], "重复")
                    self.confirm(duplicate)
                    changed = self.preview([(filename, content + b"/* rev2 */\n")])
                    self.assertEqual(changed["items"][0]["status"], "升版")
                    self.assertEqual(changed["items"][0]["comparison"]["result"], "未进行内容比对")
                    self.confirm(changed)
                self.effective(number)
                public = self.client.get(f"/api/public/drawings/{number}").json()
                self.assertEqual(public["current_revision"], "002")
                file_id = public["files"][0]["id"]
                downloaded = self.client.get(f"/api/public/drawings/{number}/files/{file_id}/download")
                self.assertEqual(downloaded.content, content + b"/* rev2 */\n")

    def test_unreadable_pdf_and_dwg_remain_explicit_import_errors(self):
        for suffix in ("pdf", "dwg"):
            preview = self.preview([(f"DEMO-MECH-91-1720A.{suffix}", b"%DEMO-UNREADABLE")])
            self.assertEqual(preview["items"][0]["status"], "导入失败")
            self.assertEqual(preview["items"][0]["file_type"], suffix)
            self.assertEqual(self.confirm(preview)["imported_files"], 0)

    def test_direct_upload_accepts_step_and_never_invokes_parser(self):
        number = "DEMO-MECH-91-1721A"
        self.client.post("/api/drawings", json={"drawing_no": number})
        for content in (
            b"ISO-10303-21;\nHEADER;\n/* first */\nENDSEC;\nDATA;\nENDSEC;\nEND-ISO-10303-21;\n",
            b"ISO-10303-21;\nHEADER;\n/* second */\nENDSEC;\nDATA;\nENDSEC;\nEND-ISO-10303-21;\n",
        ):
            with patch("app.drawing_compare.fingerprint", side_effect=AssertionError("STEP must not be parsed")):
                response = self.client.post(f"/api/drawings/{number}/files", files={"file": ("part.step", content)})
                self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(self.session.query(DrawingFile).count(), 2)
