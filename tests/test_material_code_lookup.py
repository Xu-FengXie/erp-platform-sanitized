from __future__ import annotations

import unittest

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.main import (
    MaterialCodeLookupRequest,
    MaterialSpecLookupRequest,
    list_materials,
    lookup_materials_by_codes,
    lookup_materials_by_spec,
    share_readonly_allowed,
)
from app.models import Material


def make_session():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        future=True,
    )
    Base.metadata.create_all(engine)
    factory = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)
    return factory()


def material(code: str, name: str, spec: str) -> Material:
    return Material(
        code=code,
        name=name,
        spec=spec,
        brand="测试品牌",
        product_desc="Master product description",
        product_name="Master product name",
        brand_en="MASTER BRAND",
        product_desc_en="Master product description",
        material_attr="外购",
        unit="个",
        category_prefix="1.OPT.9.8.07",
        normalized_name=name.casefold(),
        normalized_spec=spec.casefold(),
        normalized_brand="测试品牌",
    )


class MaterialCodeLookupTests(unittest.TestCase):
    def setUp(self):
        self.session = make_session()
        self.session.add_all(
            [
                material("1.OPT.9.8.07.001", "长波通滤光片", "DEMO-LPF-01"),
                material("2.ASM.01", "短段编码组件", "ASM-01"),
            ]
        )
        self.session.commit()

    def tearDown(self):
        self.session.close()

    def test_lookup_uses_exact_database_match_instead_of_serial_shape(self):
        result = lookup_materials_by_codes(
            MaterialCodeLookupRequest(codes=["2.ASM.01", "1.OPT.9.8.07"]),
            self.session,
        )

        self.assertEqual([item["code"] for item in result["items"]], ["2.ASM.01"])
        self.assertEqual(result["missing_codes"], ["1.OPT.9.8.07"])

    def test_lookup_normalizes_fullwidth_code_and_returns_master_attributes(self):
        result = lookup_materials_by_codes(
            MaterialCodeLookupRequest(codes=["１．ＯＰＴ．９．８．０７．００１（待编码）"]),
            self.session,
        )

        self.assertEqual(result["matched"], 1)
        self.assertEqual(result["items"][0]["code"], "1.OPT.9.8.07.001")
        self.assertEqual(result["items"][0]["name"], "长波通滤光片")
        self.assertEqual(result["items"][0]["spec"], "DEMO-LPF-01")

    def test_share_readonly_mode_allows_read_only_batch_lookup(self):
        self.assertTrue(share_readonly_allowed("POST", "/api/materials/lookup"))
        self.assertTrue(share_readonly_allowed("POST", "/api/materials/lookup-by-spec"))

    def test_spec_lookup_returns_exact_master_match(self):
        result = lookup_materials_by_spec(
            MaterialSpecLookupRequest(spec="DEMO-LPF-01"),
            self.session,
        )

        self.assertEqual(result["match_type"], "exact")
        self.assertEqual(result["matched"], 1)
        self.assertEqual(result["items"][0]["code"], "1.OPT.9.8.07.001")

    def test_spec_lookup_does_not_auto_choose_when_multiple_materials_share_model(self):
        self.session.add(material("1.OPT.9.8.07.002", "同型号滤光片", "DEMO-LPF-01"))
        self.session.commit()

        result = lookup_materials_by_spec(
            MaterialSpecLookupRequest(spec="DEMO-LPF-01"),
            self.session,
        )

        self.assertEqual(result["match_type"], "multiple")
        self.assertEqual(result["matched"], 2)

    def test_material_query_matches_product_description_product_name_and_english_brand(self):
        by_product_desc = list_materials(query="product description", session=self.session)
        by_product_name = list_materials(query="Master product", session=self.session)
        by_brand_en = list_materials(query="MASTER BRAND", session=self.session)

        self.assertEqual([item["code"] for item in by_product_desc], ["1.OPT.9.8.07.001", "2.ASM.01"])
        self.assertEqual([item["code"] for item in by_product_name], ["1.OPT.9.8.07.001", "2.ASM.01"])
        self.assertEqual([item["code"] for item in by_brand_en], ["1.OPT.9.8.07.001", "2.ASM.01"])

    def test_material_query_clamps_negative_limit_instead_of_returning_every_row(self):
        rows = list_materials(limit=-1, session=self.session)

        self.assertEqual(len(rows), 1)


if __name__ == "__main__":
    unittest.main()
