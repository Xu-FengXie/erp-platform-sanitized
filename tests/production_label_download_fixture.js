// Generate real download files without writing production profiles or relying on old QA files.
const { execFileSync } = require("node:child_process");
const path = require("node:path");

module.exports = (items) => {
  const hasEquipment = items.some((item) => item.template_kind === "equipment");
  const extension = hasEquipment ? (items.length > 1 ? "zip" : "docx") : "pdf";
  const contentType = extension === "docx" ? "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    : extension === "zip" ? "application/zip" : "application/pdf";
  const body = execFileSync(path.join(__dirname, "../.venv/Scripts/python.exe"), ["-c", `
import json, sys, zipfile
from io import BytesIO
from app.production_labels import build_equipment_label_docx, build_label_pdf
from app.production_label_pdf import combine_label_pdfs
items = json.load(sys.stdin)
files = []
for index, item in enumerate(items):
    equipment = item.get('template_kind') == 'equipment'
    content = (build_equipment_label_docx(item['values'], equipment_fields=item.get('equipment_fields')) if equipment
               else build_label_pdf('module', item['values'])).getvalue()
    files.append((str(index) + ('.docx' if equipment else '.pdf'), content))
if len(files) == 1:
    result = files[0][1]
elif all(name.endswith('.pdf') for name, _ in files):
    result = combine_label_pdfs([content for _, content in files])
else:
    output = BytesIO()
    with zipfile.ZipFile(output, 'w', zipfile.ZIP_DEFLATED) as archive:
        for name, content in files:
            archive.writestr(name, content)
    result = output.getvalue()
sys.stdout.buffer.write(result)
`], { cwd: path.join(__dirname, ".."), input: JSON.stringify(items) });
  return { status: 200, contentType, body,
    headers: { "Content-Disposition": `attachment; filename="Label-UI-Test.${extension}"` } };
};
