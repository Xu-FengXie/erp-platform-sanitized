"""批量导入邮件目录中的图纸文件。

导入器只把可明确解析图号的 PDF/DWG/STEP 写入图纸库；压缩包会先解到
data/drawing_import_staging，不会修改原始邮件目录。
"""

from __future__ import annotations

import hashlib
import re
import shutil
import subprocess
import zipfile
from collections import defaultdict
from email import policy
from email.parser import BytesParser
from pathlib import Path
from typing import Any, Iterable

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.database import PROJECT_DIR
from app.models import Drawing, DrawingFile, DrawingMaterialLink, Material


SUPPORTED_FILE_TYPES = {".pdf": "pdf", ".dwg": "dwg", ".step": "step", ".stp": "step"}
ARCHIVE_SUFFIXES = {".zip", ".rar", ".7z"}
DRAWING_STORAGE_DIR = PROJECT_DIR / "data" / "drawings"
DEFAULT_STAGING_DIR = PROJECT_DIR / "data" / "drawing_import_staging"

# 图号使用本地配置的前缀分段（示例：DEMO-MECH/DEMO-SHEET/DEMO-OPT/DEMO-ELEC/DEMO-PKG），不会把
# DEMO-SHEET-00-0001B_sample_panel 中的英文文件名误吞进图号。
DRAWING_NO_RE = re.compile(
    r"(?i)(?<![A-Z0-9])((?:DEMO|ELC)(?:-[A-Z0-9]+){2,6}|\d+(?:\.[A-Z0-9]+){3,7})(?![A-Z0-9])"
)


def clean_text(value: Any) -> str:
    return str(value or "").replace("\u200b", "").replace("\ufeff", "").strip()


def drawing_no_key(value: Any) -> str:
    return clean_text(value).casefold()


def drawing_category(drawing_no: str) -> str:
    upper = drawing_no.upper()
    if upper.startswith("DEMO-OPT-"):
        return "光学"
    if upper.startswith("DEMO-SHEET-") or ".DEMO.SHEET." in upper:
        return "钣金"
    if upper.startswith(("DEMO-MECH-", "DEMO-")) or ".DEMO." in upper:
        return "机加"
    return "其他"


def parse_drawing_filename(filename: str, *, drawing_prefixes: Iterable[str] = ()) -> dict[str, str] | None:
    """从文件名提取图号、版本、类别和名称；无法确认图号时返回 None。"""
    name = Path(clean_text(filename)).stem
    match = DRAWING_NO_RE.search(name)
    if not match:
        # Explicitly configured drawing prefixes can introduce new numbering families.
        for prefix in sorted({clean_text(value).rstrip("-._ ") for value in drawing_prefixes if clean_text(value)}, key=len, reverse=True):
            if not prefix:
                continue
            candidate = re.search(r"(?i)(?<![A-Z0-9])(" + re.escape(prefix)
                                  + r"[-.]?[A-Z0-9]+(?:[-.][A-Z0-9]+){0,6})(?![A-Z0-9])", name)
            if candidate and re.search(r"\d", candidate.group(1)):
                match = candidate
                break
    if not match:
        return None
    drawing_no = match.group(1)
    tail = re.sub(r"^[\s_\-—–]+", "", name[match.end():]).strip()
    tail = re.sub(r"\s*\(\d+\)\s*$", "", tail).strip()
    revision_match = re.search(r"([A-Z])$", drawing_no.upper())
    return {
        "drawing_no": drawing_no,
        "revision": revision_match.group(1) if revision_match else "A",
        "category": drawing_category(drawing_no),
        "name_cn": tail,
        "name_en": "",
    }


def safe_filename(value: str) -> str:
    name = Path(clean_text(value) or "drawing_file").name
    return re.sub(r"[^0-9A-Za-z._\-\u4e00-\u9fff]+", "_", name) or "drawing_file"


def _seven_zip_path() -> str | None:
    candidates = [
        shutil.which("7z"),
        shutil.which("7zz"),
        r"C:\Program Files\7-Zip\7z.exe",
        r"C:\Program Files (x86)\7-Zip\7z.exe",
    ]
    return next((item for item in candidates if item and Path(item).is_file()), None)


def _extract_archive(archive: Path, destination: Path) -> tuple[bool, str]:
    destination.mkdir(parents=True, exist_ok=True)
    if archive.suffix.casefold() == ".zip":
        try:
            with zipfile.ZipFile(archive) as package:
                for member in package.infolist():
                    target = (destination / member.filename).resolve()
                    if destination.resolve() not in target.parents and target != destination.resolve():
                        return False, "压缩包包含越界路径"
                package.extractall(destination)
            return True, ""
        except Exception as exc:  # pragma: no cover - depends on source archive
            return False, str(exc)
    seven_zip = _seven_zip_path()
    if not seven_zip:
        return False, "未找到 7-Zip，无法解压 RAR/7z"
    result = subprocess.run(
        [seven_zip, "x", "-y", f"-o{destination}", str(archive)],
        capture_output=True,
        text=True,
        encoding="utf-8",
        errors="replace",
        timeout=120,
    )
    return result.returncode == 0, (result.stderr or result.stdout)[-500:]


def collect_drawing_files(source_dir: Path, staging_dir: Path = DEFAULT_STAGING_DIR) -> tuple[list[tuple[Path, str]], list[dict[str, str]]]:
    """收集目录、压缩包和 EML 附件中的图纸文件，并返回来源报告。"""
    source_dir = source_dir.resolve()
    staging_dir.mkdir(parents=True, exist_ok=True)
    files: list[tuple[Path, str]] = []
    diagnostics: list[dict[str, str]] = []
    archives: list[tuple[Path, str]] = []
    for path in sorted(source_dir.rglob("*")):
        if not path.is_file():
            continue
        suffix = path.suffix.casefold()
        if suffix in SUPPORTED_FILE_TYPES:
            files.append((path, str(path)))
            continue
        if suffix == ".eml":
            try:
                message = BytesParser(policy=policy.default).parsebytes(path.read_bytes())
                for index, part in enumerate(message.iter_attachments()):
                    filename = clean_text(part.get_filename())
                    if not filename:
                        continue
                    attachment_suffix = Path(filename).suffix.casefold()
                    content = part.get_payload(decode=True) or b""
                    if not content:
                        continue
                    attachment_key = hashlib.sha256(
                        path.as_posix().encode("utf-8") + b"\0" + str(index).encode("ascii") + content
                    ).hexdigest()[:16]
                    target = staging_dir / "eml" / attachment_key / safe_filename(filename)
                    target.parent.mkdir(parents=True, exist_ok=True)
                    target.write_bytes(content)
                    source_label = f"{path}!{filename}"
                    if attachment_suffix in SUPPORTED_FILE_TYPES:
                        files.append((target, source_label))
                    elif attachment_suffix in ARCHIVE_SUFFIXES:
                        archives.append((target, source_label))
            except Exception as exc:  # pragma: no cover - malformed mailbox export
                diagnostics.append({"source_file": str(path), "status": "EML读取失败", "note": str(exc)})
            continue
        if suffix in ARCHIVE_SUFFIXES:
            archives.append((path, str(path)))

    for archive, source_label in archives:
        archive_key = hashlib.sha256(archive.read_bytes()).hexdigest()[:12]
        target = staging_dir / "archives" / archive_key
        ok, message = _extract_archive(archive, target)
        if not ok:
            diagnostics.append({"source_file": source_label, "status": "解压失败", "note": message})
            continue
        for extracted in sorted(target.rglob("*")):
            if extracted.is_file() and extracted.suffix.casefold() in SUPPORTED_FILE_TYPES:
                files.append((extracted, f"{source_label}!{extracted.relative_to(target)}"))
    return files, diagnostics


def _revision_key(value: str) -> tuple[int, str]:
    text = clean_text(value).upper()
    if len(text) == 1 and "A" <= text <= "Z":
        return (1, text)
    return (0, text)


def _storage_path(drawing_no: str, revision: str, filename: str) -> Path:
    return DRAWING_STORAGE_DIR / (drawing_no_key(drawing_no)[:2] or "__") / safe_filename(drawing_no) / safe_filename(revision) / safe_filename(filename)


def _material_index(session: Session) -> dict[str, list[Material]]:
    index: dict[str, list[Material]] = {}
    for material in session.scalars(select(Material).where(Material.spec != "")).all():
        index.setdefault(drawing_no_key(material.spec), []).append(material)
    return index


def relink_drawing_materials(
    session: Session,
    *,
    material_codes: Iterable[str] | None = None,
    linked_by: str = "物料主数据同步",
) -> list[tuple[Drawing, Material]]:
    """将新增或更新后的物料按规格型号补绑定到尚未绑定的图纸。

    图纸和物料可能有先后顺序，因此导入图纸时的一次性匹配不能覆盖全部场景。
    这里只处理唯一候选且双方都没有其它绑定的记录，已有绑定（包括人工绑定）
    永远保留；重复规格或冲突映射则留待人工处理。
    """
    requested_codes = {clean_text(code) for code in (material_codes or ()) if clean_text(code)}
    material_stmt = select(Material).where(Material.spec != "")
    if requested_codes:
        material_stmt = material_stmt.where(Material.code.in_(requested_codes))
    materials = list(session.scalars(material_stmt).all())
    if not materials:
        return []

    material_by_spec: dict[str, list[Material]] = defaultdict(list)
    for material in materials:
        key = drawing_no_key(material.spec)
        if key:
            material_by_spec[key].append(material)
    if not material_by_spec:
        return []

    drawing_stmt = select(Drawing).where(Drawing.deleted_at.is_(None))
    if requested_codes:
        drawing_stmt = drawing_stmt.where(Drawing.drawing_no_key.in_(list(material_by_spec)))
    drawings = list(session.scalars(drawing_stmt).all())
    if not requested_codes:
        drawings = [drawing for drawing in drawings if drawing.drawing_no_key in material_by_spec]
    if not drawings:
        return []
    drawing_ids = [drawing.id for drawing in drawings]
    links = list(session.scalars(select(DrawingMaterialLink).where(
        DrawingMaterialLink.drawing_id.in_(drawing_ids),
    )).all())
    link_by_drawing = {link.drawing_id: link for link in links}
    linked_material_codes = {link.material_code for link in links if clean_text(link.material_code)}
    if linked_material_codes:
        linked_material_stmt = select(Material)
        if requested_codes:
            linked_material_stmt = linked_material_stmt.where(Material.code.in_(list(linked_material_codes)))
        linked_materials = {
            material.code: material
            for material in session.scalars(linked_material_stmt).all()
        }
    else:
        linked_materials = {}
    stale_removed = False
    for drawing_id, link in list(link_by_drawing.items()):
        if link.material_code in linked_materials:
            continue
        # 物料源同步会删除已不存在的物料，但旧绑定记录没有外键级联；
        # 清除这种失效绑定后，当前物料才有机会按规格型号重新绑定。
        session.delete(link)
        link_by_drawing.pop(drawing_id, None)
        stale_removed = True
    if stale_removed:
        # 同一图号的唯一约束要求先落库删除旧绑定，再插入新绑定。
        session.flush()
    linked_drawing_by_material = {
        link.material_code: link.drawing_id
        for link in links
        if link.drawing_id in link_by_drawing
    }

    matched: list[tuple[Drawing, Material]] = []
    for drawing in drawings:
        if drawing.id in link_by_drawing:
            continue
        candidates = material_by_spec.get(drawing.drawing_no_key, [])
        if len(candidates) != 1:
            continue
        material = candidates[0]
        other_drawing_id = linked_drawing_by_material.get(material.code)
        if other_drawing_id is not None and other_drawing_id != drawing.id:
            continue
        if clean_text(material.drawing_no) and drawing_no_key(material.drawing_no) != drawing.drawing_no_key:
            continue
        session.add(DrawingMaterialLink(
            drawing_id=drawing.id,
            material_code=material.code,
            linked_by=clean_text(linked_by) or "物料主数据同步",
        ))
        material.drawing_no = drawing.drawing_no
        linked_drawing_by_material[material.code] = drawing.id
        matched.append((drawing, material))
    if matched:
        session.flush()
    return matched


def _link_exact_material(session: Session, drawing: Drawing, candidates: list[Material]) -> str:
    if len(candidates) != 1:
        return "未匹配" if not candidates else f"多匹配({len(candidates)})"
    material = candidates[0]
    existing_link = session.scalar(select(DrawingMaterialLink).where(DrawingMaterialLink.material_code == material.code))
    if existing_link and existing_link.drawing_id != drawing.id:
        return "物料已绑定其他图纸"
    if clean_text(material.drawing_no) and drawing_no_key(material.drawing_no) != drawing.drawing_no_key:
        return "物料图号冲突"
    if not existing_link:
        session.add(DrawingMaterialLink(
            drawing_id=drawing.id,
            material_code=material.code,
            linked_by="批量导入",
        ))
    material.drawing_no = drawing.drawing_no
    return material.code


def import_drawing_directory(
    session: Session,
    source_dir: str | Path,
    *,
    staging_dir: str | Path = DEFAULT_STAGING_DIR,
) -> dict[str, Any]:
    """导入邮件目录中的图纸，结果可重复执行且相同哈希不会重复写入。"""
    files, diagnostics = collect_drawing_files(Path(source_dir), Path(staging_dir))
    materials = _material_index(session)
    report_rows: list[dict[str, Any]] = list(diagnostics)
    seen_hashes: set[str] = set()
    imported_files = duplicate_files = skipped_files = failed_files = 0
    for source_path, source_label in files:
        parsed = parse_drawing_filename(source_path.name)
        if not parsed:
            skipped_files += 1
            report_rows.append({"source_file": source_label, "status": "解析失败", "note": "未识别到图号"})
            continue
        try:
            content = source_path.read_bytes()
            digest = hashlib.sha256(content).hexdigest()
            if digest in seen_hashes:
                duplicate_files += 1
                report_rows.append({"source_file": source_label, "drawing_no": parsed["drawing_no"], "status": "重复", "note": "本批次内容哈希重复"})
                continue
            seen_hashes.add(digest)
            drawing = session.scalar(select(Drawing).where(Drawing.drawing_no_key == drawing_no_key(parsed["drawing_no"])))
            if drawing is None:
                drawing = Drawing(
                    drawing_no=parsed["drawing_no"],
                    drawing_no_key=drawing_no_key(parsed["drawing_no"]),
                    name_cn=parsed["name_cn"],
                    category=parsed["category"],
                    status="草稿",
                    current_revision=parsed["revision"],
                    created_by="批量导入",
                    updated_by="批量导入",
                )
                session.add(drawing)
                session.flush()
            elif not drawing.name_cn and parsed["name_cn"]:
                drawing.name_cn = parsed["name_cn"]
            duplicate = session.scalar(select(DrawingFile).where(
                DrawingFile.drawing_id == drawing.id,
                DrawingFile.sha256 == digest,
                DrawingFile.deleted_at.is_(None),
            ))
            if duplicate:
                duplicate_files += 1
                report_rows.append({"source_file": source_label, "drawing_no": drawing.drawing_no, "status": "重复", "note": "数据库中已有相同文件"})
                continue
            file_type = SUPPORTED_FILE_TYPES[source_path.suffix.casefold()]
            revision = parsed["revision"] or drawing.current_revision or "A"
            existing = session.scalars(select(DrawingFile).where(
                DrawingFile.drawing_id == drawing.id,
                DrawingFile.file_type == file_type,
                DrawingFile.revision == revision,
                DrawingFile.deleted_at.is_(None),
            )).all()
            for old in existing:
                old.is_current = False
            target = _storage_path(drawing.drawing_no, revision, source_path.name)
            target.parent.mkdir(parents=True, exist_ok=True)
            target.write_bytes(content)
            session.add(DrawingFile(
                drawing_id=drawing.id,
                file_type=file_type,
                revision=revision,
                is_current=True,
                original_filename=clean_text(source_path.name),
                storage_path=str(target.relative_to(PROJECT_DIR)),
                sha256=digest,
                file_size=len(content),
                uploaded_by="批量导入",
            ))
            if _revision_key(revision) > _revision_key(drawing.current_revision):
                drawing.current_revision = revision
            drawing.updated_by = "批量导入"
            link_status = _link_exact_material(session, drawing, materials.get(drawing.drawing_no_key, []))
            session.flush()
            imported_files += 1
            report_rows.append({"source_file": source_label, "drawing_no": drawing.drawing_no, "file_type": file_type, "revision": revision, "status": "已导入", "material": link_status})
        except Exception as exc:  # keep the remaining batch importable
            session.rollback()
            failed_files += 1
            report_rows.append({"source_file": source_label, "drawing_no": parsed.get("drawing_no", ""), "status": "导入失败", "note": str(exc)})
    session.commit()
    return {
        "source_dir": str(Path(source_dir).resolve()),
        "staging_dir": str(Path(staging_dir).resolve()),
        "scanned_files": len(files),
        "imported_files": imported_files,
        "duplicate_files": duplicate_files,
        "skipped_files": skipped_files,
        "failed_files": failed_files,
        "report_rows": report_rows,
    }
