"""Serve font-complete derivatives of CAD PDFs without modifying the originals."""
from __future__ import annotations

from functools import lru_cache
from hashlib import file_digest, sha256
import logging
import os
from pathlib import Path
import re
from shutil import copyfileobj
from tempfile import NamedTemporaryFile
from threading import Lock

import pymupdf
from fontTools.ttLib import TTFont


_LOG = logging.getLogger(__name__)
_LOCK = Lock()
_CACHE_VERSION = "drawing-preview-v2"
_MAX_SOURCE_BYTES = 48 * 1024 * 1024
_MAX_FONT_BYTES = 32 * 1024 * 1024
_BASE14_FONTS = frozenset({
    "Courier", "Courier-Bold", "Courier-Oblique", "Courier-BoldOblique",
    "Helvetica", "Helvetica-Bold", "Helvetica-Oblique", "Helvetica-BoldOblique",
    "Times-Roman", "Times-Bold", "Times-Italic", "Times-BoldItalic", "Symbol", "ZapfDingbats",
})


class DrawingPdfFontError(ValueError):
    pass


def _font_key(name: str) -> str:
    return re.sub(r"\s+", "", name.removesuffix(" Regular")).casefold()


def _reference(value: str) -> int | None:
    match = re.fullmatch(r"\s*(\d+) \d+ R\s*", value)
    return int(match[1]) if match else None


def _font_descriptor(pdf: pymupdf.Document, xref: int) -> tuple[int, int] | None:
    kind, descendants = pdf.xref_get_key(xref, "DescendantFonts")
    if kind == "xref":
        descendants = pdf.xref_object(int(descendants.split()[0]))
    match = re.fullmatch(r"\s*\[\s*(\d+) \d+ R\s*\]\s*", descendants)
    if not match:
        return None
    child = int(match[1])
    if pdf.xref_get_key(child, "Subtype") != ("name", "/CIDFontType2"):
        return None
    if pdf.xref_get_key(child, "CIDToGIDMap") not in {("null", "null"), ("name", "/Identity")}:
        return None
    descriptor = _reference(pdf.xref_get_key(child, "FontDescriptor")[1])
    if not descriptor or any(
        pdf.xref_get_key(descriptor, key)[0] != "null"
        for key in ("FontFile", "FontFile2", "FontFile3")
    ):
        return None
    return child, descriptor


@lru_cache(maxsize=8)
def _load_font(path: Path, size: int, modified: int, name: str) -> bytes | None:
    if not 0 < size <= _MAX_FONT_BYTES:
        return None
    with TTFont(path, lazy=True) as font:
        postscript_name = font["name"].getDebugName(6)
        # Only the configured original TrueType font may be used. Never guess glyph IDs.
        if "glyf" not in font or _font_key(postscript_name or "") != name:
            return None
        if font["OS/2"].fsType & (0x0002 | 0x0100 | 0x0200):
            return None
    return path.read_bytes()


def _matching_font_bounds(name: str, head, pdf_bounds: str) -> bool:
    if name != "arialunicodems":
        return True
    # PDFs without ToUnicode rely on the original build's glyph IDs.
    if not re.fullmatch(r"\[\s*[+-]?\d+(?:\s+[+-]?\d+){3}\s*\]", pdf_bounds):
        return False
    bounds = tuple(round(getattr(head, attr) * 1000 / head.unitsPerEm)
                   for attr in ("xMin", "yMin", "xMax", "yMax"))
    return bounds == tuple(map(int, pdf_bounds[1:-1].split()))


@lru_cache(maxsize=16)
def _font_bounds_match(path: Path, size: int, modified: int, name: str, bounds: str) -> bool:
    if name != "arialunicodems":
        return True
    with TTFont(path, lazy=True) as font:
        return _matching_font_bounds(name, font["head"], bounds)


@lru_cache(maxsize=1024)
def _preview(
    source: Path,
    source_stamp: tuple[int, int],
    fonts: tuple[tuple[str, Path, int, int], ...],
    cache_dir: Path,
) -> Path:
    key = sha256(repr((_CACHE_VERSION, source, source_stamp, fonts)).encode()).hexdigest()
    target = cache_dir / f"{key}.pdf"
    if target.is_file():
        return target
    sources = {name: (path, size, modified) for name, path, size, modified in fonts}
    with pymupdf.open(source) as pdf:
        if not pdf.is_pdf or pdf.needs_pass or not 0 < len(pdf) <= 100:
            return source
        refs = {font[0]: font for page in pdf for font in page.get_fonts(full=True)}
        streams: dict[str, int] = {}
        for xref, ext, kind, base, _, encoding, *_ in refs.values():
            name = _font_key(base)
            if xref <= 0 or ext != "n/a" or kind != "Type0" or encoding != "Identity-H" or name not in sources:
                continue
            pair = _font_descriptor(pdf, xref)
            if not pair:
                continue
            if not _font_bounds_match(*sources[name], name, pdf.xref_get_key(pair[1], "FontBBox")[1]):
                continue
            font_bytes = _load_font(*sources[name], name)
            if not font_bytes:
                continue
            if name not in streams:
                stream = pdf.get_new_xref()
                pdf.update_object(stream, f"<< /Length1 {len(font_bytes)} >>")
                pdf.update_stream(stream, font_bytes)
                streams[name] = stream
            pdf.xref_set_key(pair[0], "CIDToGIDMap", "/Identity")
            pdf.xref_set_key(pair[1], "FontFile2", f"{streams[name]} 0 R")
        if not streams:
            return source

        # Reopen to discard font caches before collecting used glyphs for the subset.
        with pymupdf.open(stream=pdf.tobytes(garbage=3, deflate=True), filetype="pdf") as preview:
            preview.subset_fonts()
            cache_dir.mkdir(parents=True, exist_ok=True)
            with NamedTemporaryFile(dir=cache_dir, suffix=".tmp", delete=False) as handle:
                temporary = Path(handle.name)
            try:
                preview.save(temporary, garbage=3, deflate=True)
                temporary.replace(target)
            finally:
                temporary.unlink(missing_ok=True)
    return target


def compatible_pdf_preview(source: Path, data_dir: Path) -> Path:
    """Return the original when no matching installed font can be embedded."""
    font_dir = Path(os.environ.get("DRAWING_PREVIEW_FONT_DIR", str(data_dir / "drawing_preview_fonts")))
    cache_dir = Path(os.environ.get("DRAWING_PREVIEW_CACHE_DIR", str(data_dir / "drawing_preview_cache")))
    try:
        stat = source.stat()
        if not 0 < stat.st_size <= _MAX_SOURCE_BYTES:
            return source
        fonts = tuple(
            (_font_key(path.stem), path, info.st_size, info.st_mtime_ns)
            for path in sorted(font_dir.glob("*.ttf"))
            if (info := path.stat())
        )
        if not fonts:
            return source
        with _LOCK:
            result = _preview(source, (stat.st_size, stat.st_mtime_ns), fonts, cache_dir)
        return result if result != source and result.is_file() else source
    except pymupdf.FileDataError:
        return source
    except Exception:
        _LOG.warning("Drawing PDF font preparation failed; serving original", exc_info=True)
        return source


def _release_path(digest: str, data_dir: Path) -> Path:
    if not re.fullmatch(r"[0-9a-f]{64}", digest):
        raise DrawingPdfFontError("原文件校验码无效")
    folder = Path(os.environ.get("DRAWING_RELEASE_PDF_DIR", str(data_dir / "drawing_release_pdfs")))
    return folder / f"{digest}.pdf"


@lru_cache(maxsize=2048)
def _source_digest(path: Path, modified: int, changed: int, size: int) -> str:
    with path.open("rb") as file:
        return file_digest(file, "sha256").hexdigest()


def drawing_pdf_digest(source: Path) -> str:
    stat = source.stat()
    return _source_digest(source, stat.st_mtime_ns, stat.st_ctime_ns, stat.st_size)


def released_pdf(source: Path, data_dir: Path) -> Path:
    """Only return a derivative for the bytes currently stored at the source path."""
    target = _release_path(drawing_pdf_digest(source), data_dir)
    return target if target.is_file() else source


def drawing_pdf_original(file_id: int, digest: str, data_dir: Path) -> Path:
    folder = Path(os.environ.get("DRAWING_PDF_ORIGINALS_DIR", str(data_dir / "backups" / "drawing_pdf_originals")))
    return folder / str(file_id) / f"{digest}.pdf"


def copy_drawing_pdf_atomically(source: Path, target: Path) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=target.parent, suffix=".tmp", delete=False) as handle:
        temporary = Path(handle.name)
        try:
            with source.open("rb") as stream:
                copyfileobj(stream, handle)
            handle.flush()
            os.fsync(handle.fileno())
            handle.close()
            temporary.replace(target)
        finally:
            handle.close()
            temporary.unlink(missing_ok=True)


def replace_drawing_pdf(
    source: Path, prepared: Path, file_id: int, original_digest: str, data_dir: Path,
) -> Path:
    if drawing_pdf_digest(source) != original_digest or source == prepared:
        raise OSError("图纸原文件已变更，未执行字体嵌入替换")
    backup = drawing_pdf_original(file_id, original_digest, data_dir)
    if not backup.is_file():
        copy_drawing_pdf_atomically(source, backup)
    if drawing_pdf_digest(backup) != original_digest:
        raise OSError("图纸原件备份校验失败，未执行替换")
    copy_drawing_pdf_atomically(prepared, source)
    return backup


def _missing_fonts(pdf: pymupdf.Document) -> set[str]:
    return {
        base or resource
        for page in pdf
        for _, ext, kind, base, resource, *_ in page.get_fonts(full=True)
        # Type 3 glyphs are defined by the PDF; the standard Base 14 do not require a device font.
        if ext == "n/a" and kind != "Type3" and not (kind == "Type1" and base in _BASE14_FONTS)
    }


def prepare_drawing_release_pdf(source: Path, digest: str, data_dir: Path) -> Path:
    """Prepare a persistent downloadable copy, only if all nonstandard fonts are present."""
    target = _release_path(digest, data_dir)
    if target.is_file():
        return target
    try:
        with _LOCK, pymupdf.open(source) as original:
            if not original.is_pdf or original.needs_pass or not len(original):
                raise DrawingPdfFontError("PDF无法读取或已加密")
            missing = _missing_fonts(original)
            if not missing:
                return source
            layout = [(page.rect, page.cropbox, page.rotation) for page in original]

        prepared = compatible_pdf_preview(source, data_dir)
        with _LOCK, pymupdf.open(prepared) as candidate:
            remaining = _missing_fonts(candidate)
            if remaining:
                raise DrawingPdfFontError(f"缺少与图纸匹配且可嵌入的原字体：{'、'.join(sorted(remaining))}。请重新导出并嵌入字体")
            if [(page.rect, page.cropbox, page.rotation) for page in candidate] != layout:
                raise DrawingPdfFontError("嵌入字体后页面尺寸或方向不一致，请重新导出")
            if any(
                glyph[1] == 0 and glyph[0] not in {0, 9, 10, 13, 32}
                for page in candidate for span in page.get_texttrace() for glyph in span["chars"]
            ):
                raise DrawingPdfFontError("存在无法确认的字形，请重新导出并嵌入字体")

        target.parent.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(dir=target.parent, suffix=".tmp", delete=False) as handle:
            temporary = Path(handle.name)
            try:
                handle.write(prepared.read_bytes())
                handle.close()
                temporary.replace(target)
            finally:
                handle.close()
                temporary.unlink(missing_ok=True)
        return target
    except DrawingPdfFontError:
        raise
    except (OSError, RuntimeError, ValueError) as exc:
        raise DrawingPdfFontError("PDF无法读取或字体处理失败，请检查源文件后重试") from exc
