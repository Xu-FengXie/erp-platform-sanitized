"""Drawing groups derived from the linked material, never from storage buckets."""

import re
import unicodedata


def drawing_group(drawing_no: str, material_code: str) -> tuple[str, str]:
    code = unicodedata.normalize("NFKC", material_code or "").strip().upper()
    number = unicodedata.normalize("NFKC", drawing_no or "").upper()
    for prefix, group in (("1.DEMO.M", "机械"), ("1.DEMO.O", "光学"), ("1.DEMO.E", "电气")):
        if code == prefix or code.startswith(prefix + "."):
            if group != "机械":
                return group, ""
            tokens = set(re.findall(r"[A-Z]+", number))
            matches = [label for token, label in (("MECH", "机加"), ("SHEET", "钣金"), ("TEST", "测试")) if token in tokens]
            return group, matches[0] if len(matches) == 1 else "其它"
    return "待归类", ""
