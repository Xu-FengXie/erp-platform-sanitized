from io import BytesIO
from zipfile import ZIP_DEFLATED, ZipFile
import unittest

from app.main import workbook_from_xlsx_xml


class XlsxCompatibilityTests(unittest.TestCase):
    def test_xlsx_xml_reader_ignores_incompatible_style_records(self):
        content = BytesIO()
        with ZipFile(content, "w", ZIP_DEFLATED) as archive:
            archive.writestr("xl/workbook.xml", '''<?xml version="1.0" encoding="UTF-8"?>
                <workbook xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main"
                  xmlns:r="http://schemas.openxmlformats.org/officeDocument/2006/relationships">
                  <sheets><sheet name="进行中" sheetId="1" r:id="rId1"/></sheets>
                </workbook>''')
            archive.writestr("xl/_rels/workbook.xml.rels", '''<?xml version="1.0" encoding="UTF-8"?>
                <Relationships xmlns="http://schemas.openxmlformats.org/package/2006/relationships">
                  <Relationship Id="rId1" Type="http://schemas.openxmlformats.org/officeDocument/2006/relationships/worksheet" Target="worksheets/sheet1.xml"/>
                </Relationships>''')
            archive.writestr("xl/worksheets/sheet1.xml", '''<?xml version="1.0" encoding="UTF-8"?>
                <worksheet xmlns="http://schemas.openxmlformats.org/spreadsheetml/2006/main">
                  <sheetData>
                    <row r="1"><c r="A1" t="inlineStr"><is><t>物料代码</t></is></c><c r="B1" t="inlineStr"><is><t>物料名称</t></is></c></row>
                    <row r="2"><c r="A2" t="inlineStr"><is><t>MAT-001</t></is></c><c r="B2" t="inlineStr"><is><t>测试物料</t></is></c></row>
                  </sheetData>
                </worksheet>''')

        workbook = workbook_from_xlsx_xml(content.getvalue())
        try:
            self.assertEqual(workbook.sheetnames, ["进行中"])
            self.assertEqual(list(workbook["进行中"].values), [
                ("物料代码", "物料名称"),
                ("MAT-001", "测试物料"),
            ])
        finally:
            workbook.close()


if __name__ == "__main__":
    unittest.main()
