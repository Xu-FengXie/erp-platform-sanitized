from __future__ import annotations

from io import BytesIO
from pathlib import Path
import unittest
from unittest.mock import patch
import zipfile
import fitz
from docx import Document
from docx.oxml.ns import qn

from lxml import etree as ET
from openpyxl import load_workbook
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session
from sqlalchemy.pool import StaticPool
from fastapi import HTTPException
from fastapi.testclient import TestClient
from pydantic import ValidationError

from app.database import Base
from app.models import BomHeader, Material, ProductionLabelBomProfile, ProductionLabelProfile, ProductionOrder
from app.production_labels import (
    ELECTRICAL_FIELDS, NS, TEMPLATE_PATH, build_label_workbook, english_product_name,
    build_label_pdf, export_labels, prepare_label_rows, template_fields,
)
from app.production_label_pdf import equipment_label_rows


class ProductionLabelTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite:///:memory:", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        Base.metadata.create_all(self.engine)
        self.session = Session(self.engine)
        self.order = ProductionOrder(work_order_no="WO-DEMO-001", material_code="2.00.01.004",
                                     material_name="控制模块A", spec="DEMO1000001-24", serial_no="DEMO1000001-24-000001",
                                     planned_quantity="1", planned_finish_date="2026/08/24")
        self.material = Material(code=self.order.material_code, name=self.order.material_name,
                                 product_name="Control Module A", spec=self.order.spec,
                                 category_prefix="2.1.01", normalized_name="controlmodulea", normalized_spec="demo1000001-24", normalized_brand="")
        self.session.add_all([self.order, self.material])
        self.session.commit()
        self.values = {"serial_no": self.order.serial_no, "manufacture_date": "2026-08-24",
                       "product": "Control Module A", "model": self.order.spec}

    def tearDown(self):
        self.session.close()
        self.engine.dispose()

    def test_current_template_contains_only_two_supported_labels_and_deleted_fields_stay_deleted(self):
        self.assertEqual(template_fields("module"), ["serial_no", "manufacture_date", "product", "model"])
        self.assertEqual(len(template_fields("equipment")), 13)
        result = load_workbook(build_label_workbook("module", self.values))
        self.assertEqual(result.sheetnames, ["Module Label"])
        self.assertEqual(result.active.max_row, 6)
        self.assertEqual(result.active.max_column, 2)
        self.assertFalse(any("工单" in str(c.value) or "项目" in str(c.value) for row in result.active for c in row))

    def test_master_english_name_takes_precedence_without_translation_call(self):
        with patch("app.production_labels.offline_translate", side_effect=AssertionError("must not translate")):
            rows = prepare_label_rows(self.session, [self.order.id])
        self.assertEqual(rows[0]["values"]["product"], self.material.product_name)
        self.assertEqual(rows[0]["values"]["manufacture_date"], "2026-08-24")
        self.assertIn("计划完工日期", "".join(rows[0]["warnings"]))

    def test_close_time_precedes_planned_finish_for_label_date(self):
        self.order.closed_at = "2026/08/27 16:35:00"
        self.session.commit()
        rows = prepare_label_rows(self.session, [self.order.id])
        self.assertEqual(rows[0]["values"]["manufacture_date"], "2026-08-27")
        self.assertIn("结案时间", "".join(rows[0]["warnings"]))

    def test_missing_english_name_is_translated_without_writing_back(self):
        self.material.product_name = ""
        self.material.name = "样例装配体A"
        self.session.commit()
        rows = prepare_label_rows(self.session, [self.order.id])
        self.assertEqual(rows[0]["values"]["product"], "Example Assembly A")
        self.assertEqual(self.material.product_name, "")
        self.material.name = "新结构"
        with patch("app.production_labels.offline_translate", return_value="New Structure"):
            self.assertEqual(english_product_name(self.material, self.order)[0], "New Structure")

    def test_unknown_translation_can_be_supplied_by_user(self):
        self.material.product_name = ""
        self.material.name = "新结构"
        with patch("app.production_labels.offline_translate", return_value=""):
            row = prepare_label_rows(self.session, [self.order.id])[0]
        self.assertEqual(row["values"]["product"], "")
        with patch("app.production_labels.offline_translate", return_value=""):
            result = export_labels(self.session, [{"order_id": self.order.id, "values": self.values}])
        self.assertTrue(result.filename.endswith(".pdf"))

    def test_format_custom_paper_and_source_template_are_preserved(self):
        original = TEMPLATE_PATH.read_bytes()
        result = build_label_workbook("module", self.values)
        with zipfile.ZipFile(BytesIO(original)) as source, zipfile.ZipFile(result) as output:
            old_sheet = ET.fromstring(source.read("xl/worksheets/sheet1.xml"))
            new_sheet = ET.fromstring(output.read("xl/worksheets/sheet1.xml"))
            for tag in ("cols", "mergeCells", "pageMargins", "pageSetup"):
                self.assertEqual(ET.tostring(old_sheet.find(f"s:{tag}", NS)), ET.tostring(new_sheet.find(f"s:{tag}", NS)))
            old_heights = [r.get("ht") for r in old_sheet.findall("s:sheetData/s:row", NS)]
            self.assertEqual(old_heights, [r.get("ht") for r in new_sheet.findall("s:sheetData/s:row", NS)])
            self.assertEqual(source.read("xl/styles.xml"), output.read("xl/styles.xml"))
        self.assertEqual(TEMPLATE_PATH.read_bytes(), original)
        result.seek(0)
        sheet = load_workbook(result).active
        self.assertEqual(sheet.page_setup.paperSize, 257)
        self.assertIn("$A$1:$B$6", str(sheet.print_area))
        self.assertEqual(sheet["B3"].value, "24-Aug-2026")

    def test_english_only_and_missing_sn_or_invalid_date_are_blocked(self):
        for key, bad in (("product", "测试模块"), ("serial_no", ""), ("manufacture_date", "2026-02-31")):
            with self.subTest(key=key), self.assertRaises(ValueError):
                build_label_workbook("module", {**self.values, key: bad})
        book = load_workbook(build_label_workbook("module", {**self.values, "product": "=Module Name"}))
        self.assertEqual(book.active["B4"].data_type, "s")

    def test_equipment_missing_parameters_are_not_invented(self):
        with self.assertRaisesRegex(ValueError, "Rated Voltage"):
            build_label_workbook("equipment", self.values)
        filled = {**self.values, **dict.fromkeys(ELECTRICAL_FIELDS, "N/A"), "rated_voltage": "220 V"}
        book = load_workbook(build_label_workbook("equipment", filled))
        self.assertEqual(book.sheetnames, ["Equipment Label"])
        self.assertEqual(book.active["B7"].value, "220 V")
        self.assertEqual(book.active.max_row, 15)

    def test_long_english_name_fits_without_changing_label_row_height(self):
        name = "Automated Inspection System (DEMO-SYS-1001)"
        book = load_workbook(build_label_workbook("module", {**self.values, "product": name}))
        self.assertEqual(book.active["B4"].value, name)
        self.assertEqual(book.active["B4"].font.sz, 10)
        self.assertTrue(book.active["B4"].alignment.wrap_text)
        self.assertEqual(book.active.row_dimensions[4].height, 22.4)

    def test_batch_export_and_profile_do_not_stale_master_information(self):
        other = ProductionOrder(work_order_no="WO-DEMO-002", material_code=self.order.material_code,
                                material_name=self.order.material_name, spec=self.order.spec,
                                serial_no="DEMO1000001-24-000002", planned_finish_date="2026/09/25")
        self.session.add(other)
        self.session.commit()
        equipment_values = {**self.values, **dict.fromkeys(ELECTRICAL_FIELDS, "N/A"), "rated_voltage": "230 V"}
        result = export_labels(self.session, [
            {"order_id": self.order.id, "template_kind": "equipment", "values": equipment_values},
            {"order_id": other.id, "template_kind": "module", "values": {"product": "New Name"}},
        ])
        self.assertEqual(result.media_type, "application/zip")
        with zipfile.ZipFile(result.content) as archive:
            self.assertEqual(len(archive.namelist()), 2)
            for name in archive.namelist():
                if name.endswith(".docx"):
                    document = Document(BytesIO(archive.read(name)))
                    self.assertIn("230 V", [cell.text for row in document.tables[0].rows for cell in row.cells])
                else:
                    self.assertTrue(name.endswith(".pdf"))
                    with fitz.open(stream=archive.read(name), filetype="pdf") as pdf:
                        self.assertEqual(pdf.page_count, 1)
        self.material.product_name = "Updated Master Name"
        self.order.serial_no = "NEW-SN"
        self.session.commit()
        rows = prepare_label_rows(self.session, [self.order.id])
        self.assertEqual(rows[0]["values"]["rated_voltage"], "230 V")
        self.assertEqual(rows[0]["template_kind"], "equipment")
        self.assertEqual(rows[0]["values"]["product"], "Updated Master Name")
        self.assertEqual(rows[0]["values"]["serial_no"], "NEW-SN")
        self.assertEqual(self.session.get(ProductionLabelProfile, self.order.work_order_no).template_kind, "equipment")

    def test_bad_batch_saves_no_partial_profile(self):
        other = ProductionOrder(work_order_no="WO-DEMO-002", material_code=self.order.material_code,
                                material_name=self.order.material_name, spec=self.order.spec, serial_no="", planned_finish_date="2026/09/25")
        self.session.add(other)
        self.session.commit()
        with self.assertRaisesRegex(ValueError, "WO-DEMO-002"):
            export_labels(self.session, [{"order_id": self.order.id}, {"order_id": other.id}])
        self.assertEqual(self.session.scalars(select(ProductionLabelProfile)).all(), [])

    def test_stale_or_repeated_selection_is_rejected(self):
        with self.assertRaises(ValueError):
            prepare_label_rows(self.session, [9999])
        with self.assertRaises(ValueError):
            export_labels(self.session, [{"order_id": self.order.id}, {"order_id": self.order.id}])

    def test_api_preview_and_export_shape_and_share_access(self):
        from app.main import (
            ProductionLabelItemRequest, ProductionLabelsExportRequest, ProductionOrderExportRequest,
            export_production_labels_api, preview_production_labels_api, share_readonly_allowed,
        )
        preview = preview_production_labels_api(ProductionOrderExportRequest(order_ids=[self.order.id]), self.session)
        self.assertEqual(len(preview["templates"]), 2)
        self.assertEqual(preview["rows"][0]["values"]["product"], "Control Module A")
        response = export_production_labels_api(ProductionLabelsExportRequest(items=[
            ProductionLabelItemRequest(order_id=self.order.id, values=self.values)
        ]), self.session)
        self.assertEqual("application/pdf", response.media_type)
        self.assertIn("WO-DEMO-001", response.headers["content-disposition"])
        with self.assertRaises(HTTPException) as error:
            preview_production_labels_api(ProductionOrderExportRequest(order_ids=[999]), self.session)
        self.assertEqual(error.exception.status_code, 409)
        with self.assertRaises(ValidationError):
            ProductionLabelItemRequest(order_id=self.order.id, template_kind="semi-finished")
        self.assertFalse(share_readonly_allowed("POST", "/api/production-labels/export"))

    def test_http_download_and_validation_with_isolated_database(self):
        from app.main import app, get_session
        previous = dict(app.dependency_overrides)
        app.dependency_overrides[get_session] = lambda: self.session
        client = TestClient(app, base_url="http://testserver:8765")
        try:
            preview = client.post("/api/production-labels/preview", json={"order_ids": [self.order.id]})
            self.assertEqual(preview.status_code, 200)
            invalid = client.post("/api/production-labels/export", json={"items": [{"order_id": self.order.id, "values": {"product": "中文"}}]})
            self.assertEqual(invalid.status_code, 409)
            self.assertIn("英文", invalid.json()["detail"])
            response = client.post("/api/production-labels/export", json={"items": [{"order_id": self.order.id, "values": self.values}]})
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.headers["content-type"], "application/pdf")
            with fitz.open(stream=response.content, filetype="pdf") as pdf:
                self.assertIn("ControlModuleA", "".join(pdf[0].get_text().split()))
            preview_image = client.post("/api/production-labels/pdf-preview", json={"template_kind": "module", "values": self.values})
            self.assertEqual(preview_image.status_code, 200)
            self.assertEqual(preview_image.headers["content-type"], "image/png")
            self.assertTrue(preview_image.content.startswith(b"\x89PNG"))
            self.assertEqual(len(self.session.scalars(select(ProductionLabelProfile)).all()), 1)
            incomplete = client.post("/api/production-labels/pdf-preview", json={"template_kind": "equipment", "values": self.values})
            self.assertEqual(incomplete.status_code, 409)
            # No lifespan context: endpoint tests must not start live services.
            share_client = TestClient(app, base_url="http://testserver:8766")
            try:
                forbidden = share_client.post("/api/production-labels/export", json={"items": [{"order_id": self.order.id}]})
                self.assertEqual(forbidden.status_code, 403)
                self.assertEqual(share_client.post("/api/production-labels/pdf-preview", json={"values": self.values}).status_code, 403)
            finally:
                share_client.close()
        finally:
            client.close()
            app.dependency_overrides.clear()
            app.dependency_overrides.update(previous)

    def test_pdf_label_sizes_complete_text_and_print_scaling(self):
        for kind, size_mm in (("module", (50, 30)), ("equipment", (100, 60))):
            with self.subTest(kind=kind):
                values = {**self.values, **dict.fromkeys(ELECTRICAL_FIELDS, "N/A")}
                original = TEMPLATE_PATH.read_bytes()
                with fitz.open(stream=build_label_pdf(kind, values).getvalue(), filetype="pdf") as pdf:
                    self.assertEqual(pdf.page_count, 1)
                    page = pdf[0]
                    self.assertAlmostEqual(page.mediabox.width * 25.4 / 72, size_mm[0], places=3)
                    self.assertAlmostEqual(page.mediabox.height * 25.4 / 72, size_mm[1], places=3)
                    text = page.get_text()
                    compact_text = "".join(text.split())
                    for expected in ("Control Module A", self.values["serial_no"], "24-Aug-2026", self.values["model"]):
                        self.assertIn("".join(expected.split()), compact_text)
                    self.assertIn("PrintScaling", pdf.xref_get_key(pdf.pdf_catalog(), "ViewerPreferences")[1])
                    for block in page.get_text("dict")["blocks"]:
                        for line in block.get("lines", []):
                            for span in line["spans"]:
                                self.assertTrue(page.rect.contains(fitz.Rect(span["bbox"])))
                self.assertEqual(TEMPLATE_PATH.read_bytes(), original)

    def test_pdf_uses_source_table_alignment_fonts_and_black_header_footer(self):
        with fitz.open(stream=build_label_pdf("module", self.values).getvalue(), filetype="pdf") as pdf:
            page = pdf[0]
            spans = [span for block in page.get_text("dict")["blocks"]
                     for line in block.get("lines", []) for span in line["spans"]]
            company = next(span for span in spans if "Example Equipment" in span["text"])
            origin = next(span for span in spans if "ASSEMBLED" in span["text"])
            date = next(span for span in spans if "24-Aug-2026" in span["text"])
            self.assertEqual(company["color"], 0xFFFFFF)
            self.assertEqual(origin["color"], 0xFFFFFF)
            self.assertEqual(company["font"], "DengXian-Bold")
            self.assertEqual(date["font"], "MicrosoftYaHei")
            self.assertLess(company["bbox"][0], page.rect.width / 2)
            self.assertGreater(origin["bbox"][2], page.rect.width / 2)
            pixmap = page.get_pixmap(dpi=72, alpha=False)
            top_pixel = pixmap.pixel(3, 4)
            bottom_pixel = pixmap.pixel(3, pixmap.height - 6)
            self.assertEqual(top_pixel, (0, 0, 0))
            self.assertEqual(bottom_pixel, (0, 0, 0))

    def test_long_product_pdf_has_no_clipped_or_missing_words(self):
        name = "Automated Inspection System (DEMO-SYS-1001)"
        for kind in ("module", "equipment"):
            values = {**self.values, "product": name, **dict.fromkeys(ELECTRICAL_FIELDS, "TO BE CONFIRMED")}
            with fitz.open(stream=build_label_pdf(kind, values).getvalue(), filetype="pdf") as pdf:
                self.assertIn(name.replace(" ", ""), pdf[0].get_text().replace("\n", "").replace(" ", ""))

    def test_same_size_batch_pdf_preserves_order_and_actual_completion_date(self):
        other = ProductionOrder(work_order_no="WO-DEMO-002", material_code=self.order.material_code,
                                material_name=self.order.material_name, spec=self.order.spec,
                                serial_no="SECOND-SN", planned_finish_date="2026/09/25")
        self.order.closed_at = "2026/08/27"
        self.session.add(other)
        self.session.commit()
        result = export_labels(self.session, [{"order_id": other.id}, {"order_id": self.order.id}])
        self.assertEqual(result.media_type, "application/pdf")
        with fitz.open(stream=result.content.getvalue(), filetype="pdf") as pdf:
            self.assertEqual(pdf.page_count, 2)
            self.assertIn("SECOND-SN", pdf[0].get_text())
            self.assertIn("25-Sep-2026", pdf[0].get_text())
            self.assertIn(self.order.serial_no, pdf[1].get_text())
            self.assertIn("27-Aug-2026", pdf[1].get_text())
        equipment_values = dict.fromkeys(ELECTRICAL_FIELDS, "N/A")
        result = export_labels(self.session, [{"order_id": item.id, "template_kind": "equipment", "values": equipment_values} for item in (self.order, other)])
        self.assertEqual(result.media_type, "application/zip")
        with zipfile.ZipFile(result.content) as archive:
            self.assertEqual(len(archive.namelist()), 2)
            for name, sn, label_date in zip(archive.namelist(), (self.order.serial_no, "SECOND-SN"), ("27-Aug-2026", "25-Sep-2026")):
                self.assertTrue(name.endswith(".docx"))
                document = Document(BytesIO(archive.read(name)))
                text = " ".join(c.text for r in document.tables[0].rows for c in r.cells)
                self.assertIn(sn, "".join(text.split()))
                self.assertIn(label_date, text)

    def test_single_equipment_exports_editable_word_on_label_paper(self):
        values = {**self.values, **dict.fromkeys(ELECTRICAL_FIELDS, "N/A"), "serial_no": "DEMO-CAB-71-07"}
        result = export_labels(self.session, [{"order_id": self.order.id, "template_kind": "equipment", "values": values}])
        self.assertTrue(result.filename.endswith(".docx"))
        self.assertEqual(result.media_type, "application/vnd.openxmlformats-officedocument.wordprocessingml.document")
        document = Document(result.content)
        self.assertEqual(len(document.tables), 1)
        self.assertAlmostEqual(document.sections[0].page_width.mm, 100, places=1)
        self.assertAlmostEqual(document.sections[0].page_height.mm, 60, places=1)
        table = document.tables[0]
        self.assertEqual(len(table.columns), 4)
        self.assertEqual(len(table.rows), 9)
        self.assertEqual(table.cell(1, 0).text, "SN code")
        self.assertEqual(table.cell(1, 1).text, values["serial_no"])
        self.assertEqual(table.cell(1, 2).text, "Mfg. Date")
        self.assertEqual(table.cell(1, 3).text, "24-Aug-2026")
        self.assertEqual(table.cell(2, 1).text, "Control Module A")
        for row in table.rows[1:-1]:
            for cell in row.cells:
                for run in cell.paragraphs[0].runs:
                    self.assertTrue(run.bold)
                    self.assertGreaterEqual(run.font.size.pt, 8.5)
        for row in (table.rows[0], table.rows[-1]):
            for cell in row.cells:
                self.assertEqual(cell._tc.xpath("./w:tcPr/w:shd")[0].get(qn("w:fill")), "000000")
                self.assertEqual(str(cell.paragraphs[0].runs[0].font.color.rgb), "FFFFFF")
        with zipfile.ZipFile(BytesIO(result.content.getvalue())) as archive:
            self.assertFalse(any(name.startswith("word/media/") for name in archive.namelist()))

    def test_equipment_preview_has_the_same_four_columns_and_bold_size(self):
        values = {**self.values, **dict.fromkeys(ELECTRICAL_FIELDS, "N/A"), "serial_no": "DEMO-CAB-71-07"}
        with fitz.open(stream=build_label_pdf("equipment", values).getvalue(), filetype="pdf") as pdf:
            spans = [span for block in pdf[0].get_text("dict")["blocks"]
                     for line in block.get("lines", []) for span in line["spans"]]
            pair = [next(span for span in spans if span["text"] == text)
                    for text in ("SN code", values["serial_no"], "Mfg. Date", "24-Aug-2026")]
            self.assertEqual(len({round(span["origin"][1], 2) for span in pair}), 1)
            self.assertEqual([span["origin"][0] for span in pair], sorted(span["origin"][0] for span in pair))
            self.assertTrue(all(span["size"] >= 8.5 and "Bold" in span["font"] for span in pair))

    def test_equipment_company_and_origin_share_one_print_line(self):
        values = {**self.values, **dict.fromkeys(ELECTRICAL_FIELDS, "N/A")}
        company = "Example Equipment Technology Co., LTD"
        origin = "ASSEMBLED IN CHINA"
        with fitz.open(stream=build_label_pdf("equipment", values).getvalue(), filetype="pdf") as pdf:
            spans = [span for block in pdf[0].get_text("dict")["blocks"]
                     for line in block.get("lines", []) for span in line["spans"]]
            left = next((span for span in spans if span["text"] == company), None)
            right = next((span for span in spans if span["text"] == origin), None)
            self.assertIsNotNone(left)
            self.assertIsNotNone(right)
            self.assertAlmostEqual(left["origin"][1], right["origin"][1], places=3)
            self.assertLess(left["bbox"][2], right["bbox"][0])

        result = export_labels(self.session, [{"order_id": self.order.id, "template_kind": "equipment", "values": values}])
        header = Document(result.content).tables[0].cell(0, 0)
        self.assertEqual(header.text, f"{company}\t{origin}")
        self.assertEqual(len(header.paragraphs[0].paragraph_format.tab_stops), 1)

    def test_equipment_wraps_at_comma_without_splitting_compound_word(self):
        phase = "1wire+N+PE,Single-phase"
        values = {**self.values, **dict.fromkeys(ELECTRICAL_FIELDS, "N/A"),
                  "serial_no": "DEMO-CAB-71-0007", "product": "Electrical cabinet", "phases_wires": phase}
        with fitz.open(stream=build_label_pdf("equipment", values).getvalue(), filetype="pdf") as pdf:
            self.assertIn("Single-phase", pdf[0].get_text())
        result = export_labels(self.session, [{"order_id": self.order.id, "template_kind": "equipment", "values": values}])
        table = Document(result.content).tables[0]
        self.assertEqual(table.cell(3, 3).text, "1wire+N+PE,\nSingle-phase")

    def test_equipment_product_name_does_not_change_the_four_column_row_pattern(self):
        fields = [("serial_no", "SN code"), ("manufacture_date", "Mfg. Date"), ("product", "Product"),
                  ("model", "Model"), ("phases_wires", "Number of Phases/Wires")]
        values = {**self.values, "serial_no": "DEMO-CAB-71", "phases_wires": "Single-phase"}
        patterns = []
        for product in ("HANDLER", "Automated Inspection System (DEMO-SYS-1001)"):
            rows = equipment_label_rows(fields, {**values, "product": product}, "Company", "Country", "Address")
            patterns.append([[(cell.span, cell.text) for cell in row.cells[::2]] for row in rows[1:-1]])
        expected = [[(1, "SN code"), (1, "Mfg. Date")], [(1, "Product")], [(1, "Model"), (1, "Number of Phases/Wires")]]
        self.assertEqual(patterns, [expected, expected])

    def test_equipment_word_rejects_overflow_without_saving_parameters(self):
        fields = [{"key": f"custom_{i}", "label": "W" * 80} for i in range(20)]
        values = {field["key"]: "W" * 110 for field in fields}
        with self.assertRaisesRegex(ValueError, "内容过长"):
            export_labels(self.session, [{"order_id": self.order.id, "template_kind": "equipment",
                                         "values": values, "equipment_fields": fields}])
        self.assertEqual(self.session.scalars(select(ProductionLabelProfile)).all(), [])

    def test_overlong_pdf_text_is_rejected_without_saving_profile(self):
        with self.assertRaisesRegex(ValueError, "内容过长"):
            export_labels(self.session, [{"order_id": self.order.id, "values": {"serial_no": "W" * 110}}])
        self.assertEqual(self.session.scalars(select(ProductionLabelProfile)).all(), [])

    def test_equipment_custom_fields_drive_word_and_survive_reopen(self):
        fields = [{"key": "model", "label": "Equipment Model"},
                  {"key": "custom_power", "label": "Power Supply"},
                  {"key": "serial_no", "label": "Serial Number"}]
        values = {**self.values, **dict.fromkeys(ELECTRICAL_FIELDS, "N/A"), "custom_power": "220 VAC"}
        result = export_labels(self.session, [{"order_id": self.order.id, "template_kind": "equipment",
                                              "values": values, "equipment_fields": fields}])
        document = Document(result.content)
        text = "".join("".join(c.text.split()) for r in document.tables[0].rows for c in r.cells)
        self.assertIn("EquipmentModel", text)
        self.assertIn("PowerSupply", text)
        self.assertIn("220VAC", text)
        self.assertNotIn("RatedVoltage", text)
        self.assertLess(text.index("EquipmentModel"), text.index("PowerSupply"))
        self.assertAlmostEqual(document.sections[0].page_width.mm, 100, places=1)
        self.order.serial_no = "LATEST-SN"
        self.material.product_name = "Latest Product"
        self.session.commit()
        row = prepare_label_rows(self.session, [self.order.id])[0]
        self.assertEqual(row["equipment_fields"], fields)
        self.assertEqual(row["values"]["custom_power"], "220 VAC")
        self.assertEqual(row["values"]["serial_no"], "LATEST-SN")
        self.assertEqual(row["values"]["product"], "Latest Product")

    def test_equipment_removed_fields_are_not_required_and_invalid_layout_is_atomic(self):
        fields = [{"key": "custom_power", "label": "Power"}]
        export_labels(self.session, [{"order_id": self.order.id, "template_kind": "equipment",
                                     "values": {"custom_power": "220 V"}, "equipment_fields": fields}])
        saved = self.session.get(ProductionLabelProfile, self.order.work_order_no).values_json
        for invalid in ([], fields * 2, [{"key": "x", "label": "中文"}]):
            with self.subTest(fields=invalid), self.assertRaises(ValueError):
                export_labels(self.session, [{"order_id": self.order.id, "template_kind": "equipment",
                                             "values": {"custom_power": "220 V"}, "equipment_fields": invalid}])
            self.assertEqual(self.session.get(ProductionLabelProfile, self.order.work_order_no).values_json, saved)

    def test_custom_equipment_preview_and_export_use_the_same_http_schema(self):
        from app.main import app, get_session
        previous = dict(app.dependency_overrides)
        app.dependency_overrides[get_session] = lambda: self.session
        fields = [{"key": "custom_power", "label": "Power Supply"}]
        client = TestClient(app, base_url="http://testserver:8765")
        try:
            preview = client.post("/api/production-labels/pdf-preview", json={
                "template_kind": "equipment", "values": {"custom_power": ""}, "equipment_fields": fields})
            self.assertEqual(preview.status_code, 200, preview.text[:200])
            self.assertTrue(preview.content.startswith(b"\x89PNG"))
            response = client.post("/api/production-labels/export", json={"items": [{
                "order_id": self.order.id, "template_kind": "equipment", "values": {"custom_power": "220 V"},
                "equipment_fields": fields}]})
            self.assertEqual(response.status_code, 200, response.text[:200])
            self.assertEqual(response.headers["content-type"], "application/vnd.openxmlformats-officedocument.wordprocessingml.document")
            document = Document(BytesIO(response.content))
            self.assertEqual(document.tables[0].cell(1, 0).text, "Power Supply")
            self.assertEqual(document.tables[0].cell(1, 1).text, "220 V")
        finally:
            client.close()
            app.dependency_overrides.clear()
            app.dependency_overrides.update(previous)

    def test_bom_category_selects_label_kind_automatically(self):
        header = BomHeader(structure_code=self.order.material_code, kingdee_bom_code="BOM-FINISHED-001",
                           bom_name="整机", parent_name=self.order.material_name, bom_category="finished")
        self.order.bom_code = header.kingdee_bom_code
        self.session.add(header)
        self.session.commit()

        row = prepare_label_rows(self.session, [self.order.id])[0]

        self.assertEqual(row["bom_category"], "finished")
        self.assertEqual(row["template_kind"], "equipment")
        self.assertEqual(row["template_kind_source"], "BOM分类")

    def test_same_bom_reuses_first_label_parameters_but_refreshes_sn_and_date(self):
        header = BomHeader(structure_code=self.order.material_code, kingdee_bom_code="BOM-MODULE-001",
                           bom_name="模块", parent_name=self.order.material_name, bom_category="module")
        self.order.bom_code = header.kingdee_bom_code
        other = ProductionOrder(work_order_no="WO-DEMO-002", material_code=self.order.material_code,
                                material_name=self.order.material_name, spec=self.order.spec,
                                serial_no="SECOND-SN", planned_finish_date="2026/09/25",
                                bom_code=header.kingdee_bom_code)
        self.session.add_all([header, other])
        self.session.commit()
        first_values = {**self.values, "product": "Shared Module", "model": "MODEL-A",
                        "mass": "12 kg"}

        export_labels(self.session, [{"order_id": self.order.id, "values": first_values}])
        self.order.serial_no = "LATEST-SN"
        self.order.planned_finish_date = "2026/10/01"
        self.session.commit()

        rows = prepare_label_rows(self.session, [self.order.id, other.id])

        self.assertEqual([row["template_kind"] for row in rows], ["module", "module"])
        self.assertEqual(rows[0]["values"]["product"], "Shared Module")
        self.assertEqual(rows[1]["values"]["product"], "Shared Module")
        self.assertEqual(rows[0]["values"]["model"], "MODEL-A")
        self.assertEqual(rows[1]["values"]["model"], "MODEL-A")
        self.assertEqual(rows[0]["values"]["mass"], "12 kg")
        self.assertEqual(rows[1]["values"]["mass"], "12 kg")
        self.assertEqual(rows[0]["values"]["serial_no"], "LATEST-SN")
        self.assertEqual(rows[1]["values"]["serial_no"], "SECOND-SN")
        self.assertEqual(rows[0]["values"]["manufacture_date"], "2026-10-01")
        self.assertEqual(rows[1]["values"]["manufacture_date"], "2026-09-25")
        self.assertIsNotNone(self.session.get(ProductionLabelBomProfile, header.kingdee_bom_code))


if __name__ == "__main__":
    unittest.main()
