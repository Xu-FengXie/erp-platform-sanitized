from __future__ import annotations

import io
from unittest.mock import patch
import tempfile
import unittest
import zipfile
from email.message import EmailMessage
from pathlib import Path
from types import SimpleNamespace

import pymupdf
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.pool import StaticPool
from sqlalchemy.orm import sessionmaker

from app.database import Base, get_session
from app.main import DRAWING_STORAGE_DIR, app, deduplicate_drawing_files, share_readonly_allowed
from app.models import DrawingFile, Material, MaterialManagementDetail
from app.drawing_import import collect_drawing_files, parse_drawing_filename
from app.drawing_preview import _matching_font_bounds
from test_drawing_content_compare import make_pdf

PROJECT = __import__("pathlib").Path(__file__).resolve().parents[1]


class DrawingFontCompatibilityTests(unittest.TestCase):
    def test_same_name_is_not_enough_to_embed_arial_unicode(self):
        head = SimpleNamespace(unitsPerEm=2048, xMin=-2071, yMin=-675, xMax=4629, yMax=2208)
        self.assertTrue(_matching_font_bounds("arialunicodems", head, "[-1011 -330 2260 1078]"))
        self.assertFalse(_matching_font_bounds("arialunicodems", head, "[-1011 -279 2260 1074]"))
        self.assertFalse(_matching_font_bounds("arialunicodems", head, "null"))
        self.assertTrue(_matching_font_bounds("hyswlongfangsong", head, "null"))


def make_session():
    engine = create_engine(
        "sqlite://",
        future=True,
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,
    )
    Base.metadata.create_all(engine)
    return sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)()


class DrawingManagementApiTests(unittest.TestCase):
    def test_approval_replaces_library_pdf_retains_original_and_skips_repeat_upload(self):
        font = PROJECT / "data" / "fonts" / "label-deng-regular.ttf"
        if not font.is_file():
            self.skipTest("Drawing fixture font is not installed")
        with pymupdf.open() as pdf:
            page = pdf.new_page(width=300, height=200)
            page.draw_rect(pymupdf.Rect(20, 20, 280, 180))
            font_xref = page.insert_font(fontname="Fixture", fontfile=font)
            page.insert_text((30, 100), "Dimension 10.50", fontname="Fixture", fontsize=18)
            expected = page.get_pixmap().samples
            child = int(pdf.xref_get_key(font_xref, "DescendantFonts")[1].lstrip("[ ").split()[0])
            descriptor = int(pdf.xref_get_key(child, "FontDescriptor")[1].split()[0])
            pdf.xref_set_key(descriptor, "FontFile2", "null")
            pdf.xref_set_key(font_xref, "ToUnicode", "null")
            original = pdf.tobytes(garbage=3)
        with pymupdf.open(stream=original, filetype="pdf") as pdf:
            self.assertNotEqual(pdf[0].get_pixmap().samples, expected)

        with tempfile.TemporaryDirectory(dir=PROJECT / "data") as folder:
            root = Path(folder)
            fonts = root / "fonts"
            fonts.mkdir()
            (fonts / "DengXian.ttf").write_bytes(font.read_bytes())
            with patch("app.main.DRAWING_STORAGE_DIR", root / "originals"), patch.dict(
                "os.environ", {
                    "DRAWING_PREVIEW_FONT_DIR": str(fonts), "DRAWING_PREVIEW_CACHE_DIR": str(root / "cache"),
                    "DRAWING_RELEASE_PDF_DIR": str(root / "published"),
                    "DRAWING_PDF_ORIGINALS_DIR": str(root / "original-backups"),
                },
            ):
                self.client.post("/api/drawings", json={"drawing_no": "FONT-PREVIEW-001"}).raise_for_status()
                uploaded = self.client.post(
                    "/api/drawings/FONT-PREVIEW-001/files",
                    files={"file": ("part.pdf", original, "application/pdf")},
                ).raise_for_status()
                file_id = uploaded.json()["files"][0]["id"]
                base = "/api/public/drawings/FONT-PREVIEW-001"
                self.assertEqual(self.client.get(base + "/preview").status_code, 404)
                approved = self.client.post("/api/drawings/FONT-PREVIEW-001/approve", json={})
                self.assertEqual(approved.status_code, 200, approved.text)
                self.assertEqual(len(list((root / "published").glob("*.pdf"))), 1)
                response = self.client.get(base + "/preview").raise_for_status()
                self.assertNotEqual(response.content, original)
                with pymupdf.open(stream=response.content, filetype="pdf") as pdf:
                    self.assertEqual(pdf[0].get_pixmap().samples, expected)
                self.assertEqual(self.client.get(f"{base}/files/{file_id}/preview").content, response.content)
                self.assertEqual(self.client.get(f"{base}/files/{file_id}/download").content, response.content)
                record = self.session.get(DrawingFile, file_id)
                self.assertEqual((PROJECT / record.storage_path).read_bytes(), response.content)
                from hashlib import sha256
                self.assertEqual(record.sha256, sha256(response.content).hexdigest())
                self.assertEqual(record.file_size, len(response.content))
                self.assertEqual(next((root / "original-backups").rglob("*.pdf")).read_bytes(), original)
                duplicate = self.client.post(
                    "/api/drawings/FONT-PREVIEW-001/files",
                    files={"file": ("part.pdf", original, "application/pdf")},
                ).raise_for_status().json()
                self.assertEqual(duplicate["upload_status"], "重复")
                self.assertEqual(len(duplicate["files"]), 1)
                archive = self.client.post("/api/public/drawings/download", json={"drawing_nos": ["FONT-PREVIEW-001"]})
                with zipfile.ZipFile(io.BytesIO(archive.raise_for_status().content)) as bundle:
                    self.assertEqual(bundle.read("FONT-PREVIEW-001/001/part.pdf"), response.content)

    def test_missing_original_font_keeps_previous_revision_and_allows_other_batch_items(self):
        with pymupdf.open() as pdf:
            page = pdf.new_page()
            page.insert_text((20, 40), "12.34")
            ready = pdf.tobytes()
            xref = page.get_fonts()[0][0]
            pdf.xref_set_key(xref, "BaseFont", "/MissingOriginalTestFont")
            blocked = pdf.tobytes()
        with tempfile.TemporaryDirectory(dir=PROJECT / "data") as folder, patch(
            "app.main.DRAWING_STORAGE_DIR", Path(folder) / "files",
        ):
            self.client.post("/api/drawings", json={"drawing_no": "FONT-MISSING-001"}).raise_for_status()
            self.client.post(
                "/api/drawings/FONT-MISSING-001/files",
                files={"file": ("ready.pdf", ready, "application/pdf")},
            ).raise_for_status()
            self.client.post("/api/drawings/FONT-MISSING-001/approve", json={}).raise_for_status()
            self.client.post(
                "/api/drawings/FONT-MISSING-001/files",
                files={"file": ("blocked.pdf", blocked, "application/pdf")}, data={"revision": "002"},
            ).raise_for_status()
            self.client.post("/api/drawings", json={"drawing_no": "FONT-READY-001"}).raise_for_status()
            result = self.client.post("/api/drawings/batch", json={
                "drawing_nos": ["FONT-MISSING-001", "FONT-READY-001"], "action": "effective",
            }).raise_for_status().json()
            self.assertEqual(result["count"], 1)
            self.assertEqual(result["failed"][0]["drawing_no"], "FONT-MISSING-001")
            self.assertIn("MissingOriginalTestFont", result["failed"][0]["detail"])
            self.assertEqual(self.client.get("/api/public/drawings/FONT-MISSING-001/preview").content, ready)
            self.assertEqual(self.client.get("/api/drawings/FONT-MISSING-001").json()["pending_revision"], "002")

    def test_drawing_search_includes_live_linked_material_information(self):
        material = self.session.query(Material).filter_by(code="1.DEMO.M.1.001").one()
        material.product_desc = "精密定位组件"
        material.product_name = "Precision bracket"
        material.product_desc_en = "Positioning assembly"
        material.brand = "测试品牌"
        material.brand_en = "Test Brand"
        material.unit = "个"
        self.session.add(MaterialManagementDetail(
            source_type="在途", material_code=material.code, supplier="测试供应商",
        ))
        self.session.commit()
        response = self.client.post('/api/drawings', json={
            'drawing_no': 'DEMO-LEGACY-810002', 'name_cn': '图纸标题',
            'material': 'legacy-material-only', 'surface_treatment': 'legacy-surface-only',
        })
        self.assertEqual(response.status_code, 200, response.text)
        row = response.json()
        self.assertEqual(row['material_code'], material.code)
        self.assertEqual(row['material_name'], material.name)
        self.assertEqual(row['material_description'], material.product_desc)
        self.assertEqual(row['material_supplier'], '测试供应商')
        self.assertEqual(row['material_unit'], '个')
        for keyword in (material.code.lower(), '测试物料', '精密定位', 'precision',
                        'positioning', '测试供应商', '测试品牌', 'test brand', 'jg_000002'):
            with self.subTest(keyword=keyword):
                rows = self.client.get('/api/drawings', params={'query': keyword}).json()
                self.assertEqual([item['drawing_no'] for item in rows], ['DEMO-LEGACY-810002'])
        self.assertEqual(self.client.get('/api/drawings', params={'query': 'legacy-material-only'}).json(), [])
        self.assertEqual(self.client.get('/api/public/drawings', params={'query': material.code}).json(), [])
        self.client.post('/api/drawings/batch', json={'drawing_nos': ['DEMO-LEGACY-810002'], 'action': 'effective'})
        for keyword in (material.code, '精密定位', '测试供应商'):
            rows = self.client.get('/api/public/drawings', params={'query': keyword}).json()
            self.assertEqual([item['drawing_no'] for item in rows], ['DEMO-LEGACY-810002'])
            self.assertEqual(rows[0]['material_name'], material.name)
        material.product_desc = '更新后描述'
        self.session.commit()
        self.assertEqual(len(self.client.get('/api/drawings', params={'query': '更新后描述'}).json()), 1)
        self.assertEqual(self.client.get('/api/drawings', params={'query': '精密定位'}).json(), [])

    def test_public_batch_download_only_packages_selected_effective_current_files(self):
        old = make_pdf("Old drawing", "")
        current = make_pdf("Current drawing", "")
        with tempfile.TemporaryDirectory(dir=PROJECT / 'data') as folder, patch('app.main.DRAWING_STORAGE_DIR', Path(folder) / 'files'), patch('app.main.DRAWING_EXPORT_DIR', Path(folder) / 'exports'):
            for number in ('BATCH-001', 'BATCH-002', 'BATCH-PENDING'):
                self.client.post('/api/drawings', json={'drawing_no': number})
                self.client.post(f'/api/drawings/{number}/files', files={'file': (f'{number}.pdf', old, 'application/pdf')}, data={'revision':'001'})
            self.client.post('/api/drawings/BATCH-001/files', files={'file': ('current.pdf', current, 'application/pdf')}, data={'revision':'002'})
            self.client.post('/api/drawings/batch', json={'drawing_nos':['BATCH-001', 'BATCH-002'], 'action':'effective'})
            url = '/api/public/drawings/download'
            self.assertTrue(share_readonly_allowed('POST', url))
            response = self.client.post(url, json={'drawing_nos':['BATCH-001', 'batch-001', 'BATCH-002']})
            self.assertEqual(response.status_code, 200, response.text if response.status_code != 200 else '')
            with zipfile.ZipFile(io.BytesIO(response.content)) as bundle:
                self.assertEqual(set(bundle.namelist()), {'BATCH-001/002/current.pdf', 'BATCH-002/001/BATCH-002.pdf'})
                self.assertEqual(bundle.read('BATCH-001/002/current.pdf'), current)
                self.assertIsNone(bundle.testzip())
            self.assertEqual(self.client.post(url, json={'drawing_nos':[]}).status_code, 422)
            self.assertEqual(self.client.post(url, json={'drawing_nos':['BATCH-001', 'BATCH-PENDING']}).status_code, 404)
            self.client.post('/api/drawings/batch', json={'drawing_nos':['BATCH-002'], 'action':'void'})
            self.assertEqual(self.client.post(url, json={'drawing_nos':['BATCH-001', 'BATCH-002']}).status_code, 404)
            self.client.delete('/api/drawings/BATCH-001')
            self.assertEqual(self.client.post(url, json={'drawing_nos':['BATCH-001']}).status_code, 404)

    def test_public_download_requires_effective_non_deleted_drawing(self):
        original = make_pdf("Unmodified drawing", "")
        with tempfile.TemporaryDirectory(dir=PROJECT / 'data') as folder, patch('app.main.DRAWING_STORAGE_DIR', Path(folder)):
            self.client.post('/api/drawings', json={'drawing_no': 'DEMO-MECH-SHARE-001', 'category': '机加'})
            uploaded = self.client.post('/api/drawings/DEMO-MECH-SHARE-001/files', files={'file': ('part.pdf', original, 'application/pdf')})
            self.assertEqual(uploaded.status_code, 200, uploaded.text)
            file_id = uploaded.json()['files'][0]['id']
            url = f'/api/public/drawings/DEMO-MECH-SHARE-001/files/{file_id}/download'
            preview = url.replace('/download', '/preview')
            self.assertEqual(self.client.get(url).status_code, 404)
            self.assertEqual(self.client.get('/api/public/drawings').json(), [])
            self.client.post('/api/drawings/batch', json={'drawing_nos':['DEMO-MECH-SHARE-001'], 'action':'effective'})
            rows = self.client.get('/api/public/drawings').json()
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0]['files'][0]['download_url'], url)
            self.assertTrue(rows[0]['files'][0]['preview_url'].startswith('/api/public/drawings/'))
            downloaded = self.client.get(url)
            self.assertEqual(downloaded.status_code, 200)
            self.assertEqual(downloaded.content, original)
            self.assertIn('attachment', downloaded.headers['content-disposition'])
            self.assertEqual(self.client.get(preview).headers['x-frame-options'], 'SAMEORIGIN')
            self.assertEqual(self.client.get('/api/public/drawings/DEMO-MECH-SHARE-001/files/999999/download').status_code, 404)
            self.client.post('/api/drawings/batch', json={'drawing_nos':['DEMO-MECH-SHARE-001'], 'action':'void'})
            self.assertEqual(self.client.get(url).status_code, 404)
            self.assertEqual(self.client.get(preview).status_code, 404)
            self.assertEqual(self.client.get('/api/public/drawings').json(), [])
            self.client.delete('/api/drawings/DEMO-MECH-SHARE-001')
            self.assertEqual(self.client.get(url).status_code, 404)

    def test_drawing_share_page_and_readonly_routes(self):
        self.assertEqual(self.client.get('/drawing-share').status_code, 200)
        self.assertTrue(share_readonly_allowed('GET', '/drawing-share'))
        self.assertTrue(share_readonly_allowed('GET', '/api/public/drawings/TEST/files/1/download'))
        self.assertFalse(share_readonly_allowed('POST', '/api/drawings/batch'))
        self.assertFalse(share_readonly_allowed('GET', '/api/drawings'))

    def setUp(self):
        self.storage_temp = tempfile.TemporaryDirectory(dir=PROJECT / "data")
        self.storage_patch = patch("app.main.DRAWING_STORAGE_DIR", Path(self.storage_temp.name) / "files")
        self.export_patch = patch("app.main.DRAWING_EXPORT_DIR", Path(self.storage_temp.name) / "exports")
        self.upload_patch = patch("app.main.DRAWING_UPLOAD_DIR", Path(self.storage_temp.name) / "uploads")
        self.storage_patch.start()
        self.export_patch.start()
        self.upload_patch.start()
        self.session = make_session()

        def override_session():
            yield self.session

        app.dependency_overrides[get_session] = override_session
        self.client = TestClient(app)
        self.session.add_all([
            Material(
                code="1.DEMO.M.1.001", name="测试物料", spec="DEMO-LEGACY-810002",
                category_prefix="1.DEMO.M.1", normalized_name="测试物料",
                normalized_spec="DEMO-LEGACY-810002", normalized_brand="",
            ),
            Material(
                code="1.DEMO.M.1.002", name="测试物料2", spec="DEMO-LEGACY-810003",
                category_prefix="1.DEMO.M.1", normalized_name="测试物料2",
                normalized_spec="DEMO-LEGACY-810003", normalized_brand="",
            ),
        ])
        self.session.commit()

    def tearDown(self):
        app.dependency_overrides.clear()
        self.session.close()
        self.upload_patch.stop()
        self.export_patch.stop()
        self.storage_patch.stop()
        self.storage_temp.cleanup()

    def test_drawing_no_is_case_insensitive_and_approval_flow_is_explicit(self):
        created = self.client.post(
            "/api/drawings",
            json={"drawing_no": "DEMO-LEGACY-810001", "name_cn": "测试支架", "category": "机加"},
        )
        self.assertEqual(created.status_code, 200, created.text)
        self.assertEqual(created.json()["status"], "待生效")

        duplicate = self.client.post(
            "/api/drawings",
            json={"drawing_no": "demo-legacy-810001", "name_cn": "重复图号", "category": "机加"},
        )
        self.assertEqual(duplicate.status_code, 409, duplicate.text)

        drawing_no = created.json()["drawing_no"]
        approved = self.client.post(
            "/api/drawings/batch",
            json={"drawing_nos": [drawing_no], "action": "effective", "operator": "示例管理员"},
        )
        self.assertEqual(approved.status_code, 200, approved.text)
        self.assertEqual(approved.json()["status"], "已生效")

    def test_pdf_preview_is_inline_and_same_drawing_cannot_bind_two_materials(self):
        created = self.client.post(
            "/api/drawings",
            json={"drawing_no": "DEMO-LEGACY-810002", "name_cn": "预览支架", "category": "机加"},
        )
        self.assertEqual(created.status_code, 200, created.text)
        drawing_no = created.json()["drawing_no"]
        file_response = self.client.post(
            f"/api/drawings/{drawing_no}/files",
            files={"file": ("DEMO-LEGACY-810002.pdf", io.BytesIO(b"%PDF-1.4 test"), "application/pdf")},
            data={"revision": "A"},
        )
        self.assertEqual(file_response.status_code, 200, file_response.text)
        file_id = file_response.json()["files"][0]["id"]

        preview = self.client.get(f"/api/drawings/{drawing_no}/files/{file_id}/preview")
        self.assertEqual(preview.status_code, 200, preview.text)
        self.assertEqual(preview.headers.get("x-frame-options"), "SAMEORIGIN")
        self.assertIn("frame-ancestors 'self'", preview.headers.get("content-security-policy", ""))
        self.assertIn("inline", preview.headers.get("content-disposition", "").lower())
        self.assertEqual(preview.headers.get("content-type", "").split(";", 1)[0], "application/pdf")

        first = self.client.post(
            f"/api/drawings/{drawing_no}/bind-material",
            json={"material_code": "1.DEMO.M.1.001", "operator": "PMC"},
        )
        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual(first.json()["group"], "机械")
        self.assertEqual(first.json()["subgroup"], "其它")
        stored = self.session.query(DrawingFile).filter_by(id=file_id).one()
        self.assertIn("机械", stored.storage_path)
        self.assertIn("其它", stored.storage_path)
        self.assertTrue((PROJECT / stored.storage_path).is_file())
        second = self.client.post(
            f"/api/drawings/{drawing_no}/bind-material",
            json={"material_code": "1.DEMO.M.1.002", "operator": "PMC"},
        )
        self.assertEqual(second.status_code, 409, second.text)

    def test_pdf_preview_accepts_chinese_original_filename(self):
        created = self.client.post(
            "/api/drawings",
            json={"drawing_no": "DEMO-LEGACY-810004", "name_cn": "中文文件名预览", "category": "机加"},
        )
        self.assertEqual(created.status_code, 200, created.text)
        drawing_no = created.json()["drawing_no"]
        uploaded = self.client.post(
            f"/api/drawings/{drawing_no}/files",
            files={"file": ("DEMO-LEGACY-810004 支架图纸.pdf", io.BytesIO(b"%PDF-1.4 test"), "application/pdf")},
            data={"revision": "A"},
        )
        self.assertEqual(uploaded.status_code, 200, uploaded.text)
        file_id = uploaded.json()["files"][0]["id"]

        preview = self.client.get(f"/api/drawings/{drawing_no}/files/{file_id}/preview")
        self.assertEqual(preview.status_code, 200, preview.text)
        self.assertIn("inline", preview.headers.get("content-disposition", "").lower())

    def test_upload_generates_numeric_revision_and_batch_moves_files(self):
        created = self.client.post(
            "/api/drawings",
            json={"drawing_no": "DEMO-LEGACY-810005", "name_cn": "版本测试", "category": "机加"},
        )
        self.assertEqual(created.status_code, 200, created.text)
        drawing_no = created.json()["drawing_no"]
        first = self.client.post(
            f"/api/drawings/{drawing_no}/files",
            files={"file": ("DEMO-LEGACY-810005.pdf", io.BytesIO(b"%PDF-1.4 first"), "application/pdf")},
            data={"revision": ""},
        )
        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual(first.json()["files"][0]["revision"], "001")
        second = self.client.post(
            f"/api/drawings/{drawing_no}/files",
            files={"file": ("DEMO-LEGACY-810005.step", io.BytesIO(b"ISO-10303-21 second"), "application/step")},
            data={"revision": ""},
        )
        self.assertEqual(second.status_code, 200, second.text)
        self.assertEqual(second.json()["files"][-1]["revision"], "002")
        stored_files = self.session.query(DrawingFile).all()
        self.assertTrue(any("待生效" in item.storage_path for item in stored_files))

        effective = self.client.post(
            "/api/drawings/batch",
            json={"drawing_nos": [drawing_no], "action": "effective"},
        )
        self.assertEqual(effective.status_code, 200, effective.text)
        refreshed = self.client.get(f"/api/drawings/{drawing_no}")
        self.assertEqual(refreshed.json()["status"], "已生效")
        self.assertTrue(all(("已生效" if item.revision == "002" else "已作废") in item.storage_path for item in stored_files))

        package = self.client.post(
            "/api/drawings/batch",
            json={"drawing_nos": [drawing_no], "action": "package"},
        )
        self.assertEqual(package.status_code, 200, package.text)
        self.assertEqual(package.headers.get("content-type", "").split(";", 1)[0], "application/zip")

    def test_same_drawing_revision_and_format_keeps_one_file_record(self):
        created = self.client.post(
            "/api/drawings",
            json={"drawing_no": "DEMO-LEGACY-810006", "name_cn": "重复版本测试", "category": "机加"},
        )
        self.assertEqual(created.status_code, 200, created.text)
        drawing_no = created.json()["drawing_no"]

        first = self.client.post(
            f"/api/drawings/{drawing_no}/files",
            files={"file": ("DEMO-LEGACY-810006.pdf", io.BytesIO(b"%PDF-1.4 first"), "application/pdf")},
            data={"revision": "001"},
        )
        second = self.client.post(
            f"/api/drawings/{drawing_no}/files",
            files={"file": ("DEMO-LEGACY-810006-replaced.pdf", io.BytesIO(b"%PDF-1.4 replaced"), "application/pdf")},
            data={"revision": "001"},
        )
        self.assertEqual(first.status_code, 200, first.text)
        self.assertEqual(second.status_code, 200, second.text)

        records = self.session.query(DrawingFile).filter_by(
            drawing_id=created.json()["id"], file_type="pdf", revision="001"
        ).filter(DrawingFile.deleted_at.is_(None)).all()
        self.assertEqual(len(records), 1)
        self.assertEqual(records[0].sha256, __import__("hashlib").sha256(b"%PDF-1.4 first").hexdigest())
        latest = self.session.query(DrawingFile).filter_by(drawing_id=created.json()["id"], revision="002").one()
        self.assertEqual(latest.sha256, __import__("hashlib").sha256(b"%PDF-1.4 replaced").hexdigest())
        self.assertTrue(latest.is_current)

    def test_startup_cleanup_marks_historical_duplicate_file_records_deleted(self):
        created = self.client.post(
            "/api/drawings",
            json={"drawing_no": "DEMO-LEGACY-810008", "name_cn": "历史重复测试", "category": "机加"},
        )
        self.assertEqual(created.status_code, 200, created.text)
        drawing_id = created.json()["id"]
        self.session.add_all([
            DrawingFile(drawing_id=drawing_id, file_type="pdf", revision="001", is_current=True, sha256="old", storage_path=""),
            DrawingFile(drawing_id=drawing_id, file_type="pdf", revision="001", is_current=True, sha256="new", storage_path=""),
        ])
        self.session.commit()
        removed = deduplicate_drawing_files(self.session)
        self.session.commit()
        self.assertEqual(removed, 1)
        active = self.session.query(DrawingFile).filter_by(drawing_id=drawing_id, file_type="pdf", revision="001").filter(DrawingFile.deleted_at.is_(None)).all()
        self.assertEqual(len(active), 1)
        self.assertTrue(active[0].is_current)

    def test_bulk_drawing_import_creates_records_and_reports_unparseable_files(self):
        response = self.client.post(
            "/api/drawings/import",
            files=[
                ("files", ("DEMO-MECH-91-1007A 测试支架.pdf", io.BytesIO(b"%PDF-1.4 bulk"), "application/pdf")),
                ("files", ("无法识别的文件.pdf", io.BytesIO(b"%PDF-1.4 bad"), "application/pdf")),
            ],
            data={"operator": "PMC"},
        )
        self.assertEqual(response.status_code, 200, response.text)
        preview = response.json()
        self.assertEqual(self.session.query(DrawingFile).count(), 0)
        response = self.client.post("/api/drawings/import/confirm", json={"token": preview["token"]})
        self.assertEqual(response.status_code, 200, response.text)
        payload = response.json()
        self.assertEqual(payload["imported_files"], 1)
        self.assertEqual(payload["failed_files"], 1)
        self.assertEqual(payload["items"][0]["revision"], "001")
        self.assertEqual(self.session.query(DrawingFile).filter_by(revision="001").count(), 1)

    def test_open_drawing_folder_returns_storage_path(self):
        with patch.object(__import__("app.main", fromlist=["os"]).os, "startfile", create=True) as startfile:
            response = self.client.post("/api/drawings/open-folder")
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(Path(response.json()["path"]), Path(self.storage_temp.name) / "files")
        startfile.assert_called_once()

    def test_new_drawing_auto_binds_one_exact_material_spec_match(self):
        created = self.client.post(
            "/api/drawings",
            json={"drawing_no": "DEMO-LEGACY-810002", "name_cn": "自动绑定支架", "category": "机加"},
        )
        self.assertEqual(created.status_code, 200, created.text)
        self.assertEqual(created.json()["material_code"], "1.DEMO.M.1.001")

    def test_drawing_relinks_when_material_master_is_added_after_drawing(self):
        created = self.client.post(
            "/api/drawings",
            json={
                "drawing_no": "1.DEMO.E.1.001",
                "name_cn": "后补物料的图纸",
                "group_override": "mechanical-packaging",
            },
        )
        self.assertEqual(created.status_code, 200, created.text)
        self.assertEqual(created.json()["material_code"], "")
        self.assertEqual(created.json()["grouping_mode"], "手动指定")

        self.session.add(Material(
            code="1.DEMO.E.1.001",
            name="后补物料",
            spec=" 1.DEMO.E.1.001 ",
            category_prefix="1.DEMO.E",
            normalized_name="后补物料",
            normalized_spec="1.elc.1.001",
            normalized_brand="",
        ))
        self.session.commit()

        rows = self.client.get("/api/drawings", params={"query": "后补物料"})
        self.assertEqual(rows.status_code, 200, rows.text)
        row = rows.json()[0]
        self.assertEqual(row["material_code"], "1.DEMO.E.1.001")
        self.assertEqual(row["material_name"], "后补物料")
        self.assertEqual(row["group_override"], "mechanical-packaging")
        self.assertEqual(row["grouping_mode"], "手动指定")

        stored = self.session.query(Material).filter_by(code="1.DEMO.E.1.001").one()
        self.assertEqual(stored.drawing_no, "1.DEMO.E.1.001")

    def test_drawing_relinks_after_the_previous_material_is_removed(self):
        created = self.client.post(
            "/api/drawings",
            json={"drawing_no": "DEMO-LEGACY-810003", "name_cn": "替换物料的图纸"},
        )
        self.assertEqual(created.status_code, 200, created.text)
        self.session.delete(self.session.query(Material).filter_by(code="1.DEMO.M.1.002").one())
        self.session.add(Material(
            code="1.DEMO.O.1.003",
            name="替换后的物料",
            spec="DEMO-LEGACY-810003",
            category_prefix="1.DEMO.O",
            normalized_name="替换后的物料",
            normalized_spec="demo-legacy-810003",
            normalized_brand="",
        ))
        self.session.commit()

        response = self.client.get("/api/drawings/DEMO-LEGACY-810003")
        self.assertEqual(response.status_code, 200, response.text)
        self.assertEqual(response.json()["material_code"], "1.DEMO.O.1.003")
        self.assertEqual(
            self.session.query(Material).filter_by(code="1.DEMO.O.1.003").one().drawing_no,
            "DEMO-LEGACY-810003",
        )

    def test_share_allows_only_public_drawing_queries(self):
        self.assertTrue(share_readonly_allowed("GET", "/api/public/drawings"))
        self.assertTrue(share_readonly_allowed("GET", "/api/public/drawings/DEMO-LEGACY-810001"))
        self.assertTrue(share_readonly_allowed("GET", "/api/public/drawings/DEMO-LEGACY-810001/files/1/preview"))
        self.assertFalse(share_readonly_allowed("POST", "/api/drawings"))

    def test_drawing_workbench_and_share_material_entry_are_present(self):
        page = (PROJECT / "app" / "static" / "drawings.html").read_text(encoding="utf-8")
        script = (PROJECT / "app" / "static" / "drawings.js").read_text(encoding="utf-8")
        share_script = (PROJECT / "app" / "static" / "material_share.js").read_text(encoding="utf-8")
        self.assertIn('id="drawingList"', page)
        self.assertIn('id="drawingDetail"', page)
        self.assertIn("/api/drawings", script)
        self.assertIn("preview_url", script)
        self.assertNotIn('{ key: "drawing_no", label: "图号" }', share_script)
        self.assertIn('key === "spec"', share_script)
        self.assertIn("drawing-preview-link", share_script)
        self.assertIn("drawing_preview_url", share_script)
        self.assertIn('id="drawingSelectAll"', page)
        self.assertIn('id="drawingImportInput"', page)
        self.assertIn('id="openDrawingFolderBtn"', page)
        self.assertIn("/api/drawings/import", script)
        self.assertIn("data-drawing-dropzone", page)

    def test_share_material_spec_only_links_to_an_effective_pdf(self):
        created = self.client.post(
            "/api/drawings",
            json={"drawing_no": "DEMO-LEGACY-810002", "name_cn": "预览支架", "category": "机加"},
        )
        self.assertEqual(created.status_code, 200, created.text)
        drawing_no = created.json()["drawing_no"]
        uploaded = self.client.post(
            f"/api/drawings/{drawing_no}/files",
            files={"file": ("DEMO-LEGACY-810002.pdf", make_pdf("Drawing preview", ""), "application/pdf")},
            data={"revision": "A"},
        )
        self.assertEqual(uploaded.status_code, 200, uploaded.text)
        self.assertEqual(
            self.client.post("/api/drawings/batch", json={"drawing_nos": [drawing_no], "action": "effective", "operator": "示例管理员"}).status_code,
            200,
        )

        rows = self.client.get("/api/materials?query=DEMO-LEGACY-810002&compact=1").json()
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["spec"], "DEMO-LEGACY-810002")
        pdf_id = uploaded.json()["files"][0]["id"]
        self.assertEqual(rows[0]["drawing_preview_url"], f"/api/public/drawings/DEMO-LEGACY-810002/preview?v={pdf_id}")
        for endpoint in (
            "/api/materials?query=DEMO-LEGACY-810002&page=1&page_size=100",
            "/api/material-management/items?query=DEMO-LEGACY-810002&page=1&page_size=100",
        ):
            response = self.client.get(endpoint)
            self.assertEqual(response.status_code, 200, response.text)
            self.assertEqual(response.json()["rows"][0]["drawing_preview_url"], rows[0]["drawing_preview_url"])

        rows_without_drawing = self.client.get("/api/materials?query=DEMO-LEGACY-810003&compact=1").json()
        self.assertEqual(len(rows_without_drawing), 1)
        self.assertEqual(rows_without_drawing[0].get("drawing_preview_url", ""), "")

    def test_drawing_filename_parser_handles_common_codes_and_revisions(self):
        parsed = parse_drawing_filename("DEMO-SHEET-92-1444A 控制器固定板 controller mounting plate.pdf")
        self.assertEqual(parsed["drawing_no"], "DEMO-SHEET-92-1444A")
        self.assertEqual(parsed["revision"], "A")
        self.assertEqual(parsed["category"], "钣金")

        parsed = parse_drawing_filename("DEMO-MISC-91-10164-0 target test adapter.STEP")
        self.assertEqual(parsed["drawing_no"], "DEMO-MISC-91-10164-0")
        self.assertEqual(parsed["revision"], "A")

        parsed = parse_drawing_filename("DEMO-OPT-93-1011B Holder反射镜 Holder mirror(1).dwg")
        self.assertEqual(parsed["drawing_no"], "DEMO-OPT-93-1011B")
        self.assertEqual(parsed["revision"], "B")
        self.assertEqual(parsed["category"], "光学")

        parsed = parse_drawing_filename("1.DEMO.M.OM.0118A.STEP")
        self.assertEqual(parsed["drawing_no"], "1.DEMO.M.OM.0118A")
        self.assertEqual(parsed["revision"], "A")

        self.assertIsNone(parse_drawing_filename("采购报价单_2026.pdf"))

    def test_packaging_drawing_filenames_keep_pkg_number_and_name(self):
        for index, label in enumerate((
            "减震底座 Shock-absorbing base", "减震盖 Damping cover",
            "附件盖 Attachment seal", "减震底座 Shock-absorbing base",
            "减震盖 Damping cover", "减震包装箱 Shock-absorbing packaging box",
        ), start=1):
            with self.subTest(index=index):
                number = f"DEMO-PKG-01-{index:04d}A"
                parsed = parse_drawing_filename(f"{number} {label}.pdf")
                self.assertIsNotNone(parsed)
                self.assertEqual(parsed["drawing_no"], number)
                self.assertEqual(parsed["name_cn"], label)
        self.assertEqual(parse_drawing_filename("demo-pkg-01-0001a_减震底座.stp")["drawing_no"], "demo-pkg-01-0001a")
        for filename in ("包装清单_2026.pdf", "DEMO-PKG-报价单.pdf", "XDEMO-PKG-01-0001A.pdf"):
            self.assertIsNone(parse_drawing_filename(filename))

    def test_collect_drawing_files_extracts_eml_attachments_without_touching_source(self):
        with tempfile.TemporaryDirectory() as temp_dir:
            source = Path(temp_dir) / "mail"
            staging = Path(temp_dir) / "staging"
            source.mkdir()
            message = EmailMessage()
            message["From"] = "ops@example.com"
            message["To"] = "engineering@example.com"
            message["Subject"] = "drawing"
            message.set_content("see attachment")
            message.add_attachment(
                b"%PDF-1.4 test",
                maintype="application",
                subtype="pdf",
                filename="DEMO-MECH-91-1001A 测试件.pdf",
            )
            mail_path = source / "drawing.eml"
            mail_path.write_bytes(bytes(message))

            files, diagnostics = collect_drawing_files(source, staging)

            self.assertFalse(diagnostics)
            self.assertEqual(len(files), 1)
            self.assertTrue(files[0][0].is_file())
            self.assertEqual(files[0][0].read_bytes(), b"%PDF-1.4 test")
            self.assertEqual(mail_path.read_bytes(), bytes(message))


if __name__ == "__main__":
    unittest.main()
