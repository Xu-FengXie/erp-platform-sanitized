"""Build small embedded font subsets used by printable equipment labels."""
from __future__ import annotations

from pathlib import Path

from fontTools import subset
from fontTools.ttLib import TTFont


PROJECT_DIR = Path(__file__).resolve().parents[1]
FONT_DIR = PROJECT_DIR / "data" / "fonts"
UNICODES = set(range(0x20, 0x250)) | set(range(0x2010, 0x2015)) | set(range(0x2018, 0x201A)) | {0x2026, 0x00B0}


def build(source: Path, target: Path, *, font_number: int = 0) -> None:
    options = subset.Options()
    options.set(layout_features="*")
    options.set(glyph_names=True)
    options.set(name_IDs="*")
    options.set(name_legacy=True)
    options.set(name_languages="*")
    font = TTFont(str(source), fontNumber=font_number)
    subsetter = subset.Subsetter(options=options)
    subsetter.populate(unicodes=UNICODES)
    subsetter.subset(font)
    target.parent.mkdir(parents=True, exist_ok=True)
    font.save(str(target))


def main() -> None:
    sources = {
        "label-deng-regular.ttf": (Path(r"C:\Windows\Fonts\Deng.ttf"), 0),
        "label-deng-bold.ttf": (Path(r"C:\Windows\Fonts\Dengb.ttf"), 0),
        "label-yahei-regular.ttf": (Path(r"C:\Windows\Fonts\msyh.ttc"), 0),
    }
    missing = [str(source) for source, _ in sources.values() if not source.is_file()]
    if missing:
        raise FileNotFoundError("缺少源字体：" + ", ".join(missing))
    for filename, (source, font_number) in sources.items():
        build(source, FONT_DIR / filename, font_number=font_number)
        print(filename, (FONT_DIR / filename).stat().st_size)


if __name__ == "__main__":
    main()
