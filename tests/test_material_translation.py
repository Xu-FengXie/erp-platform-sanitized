import os
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

from app.database import Base
from app.main import (
    BatchMaterialRequest,
    MaterialCreateRequest,
    batch_create_materials,
    share_readonly_allowed,
)
import app.material_translation as material_translation
import platform_service
from app.material_translation import translate_material_items
from app.models import Material, MaterialCategory


def make_session():
    engine = create_engine(
        "sqlite:///:memory:",
        connect_args={"check_same_thread": False},
        future=True,
    )
    Base.metadata.create_all(engine)
    session_factory = sessionmaker(bind=engine, autoflush=False, autocommit=False, future=True)
    return session_factory()


def add_material(
    session,
    code,
    name,
    product_name,
    product_desc="",
    product_desc_en="",
    brand="",
    brand_en="",
):
    session.add(
        Material(
            code=code,
            name=name,
            full_name=name,
            spec=code,
            brand=brand,
            product_desc=product_desc,
            product_name=product_name,
            brand_en=brand_en,
            product_desc_en=product_desc_en,
            material_attr="外购",
            unit="个",
            category_prefix="1.MEC.1",
            category_full_name="原材料_机械类",
            serial_number=int(code.rsplit(".", 1)[-1]),
            serial_width=3,
            normalized_name="".join(name.split()).casefold(),
            normalized_spec=code.casefold(),
            normalized_brand="".join(brand.split()).casefold(),
        )
    )


class MaterialTranslationTests(unittest.TestCase):
    def test_scheduled_runtime_selects_shared_models_independent_of_profile(self):
        with TemporaryDirectory() as directory, patch.dict(os.environ, {}, clear=True):
            root = Path(directory)
            self.assertIsNone(platform_service.configure_translation_models(root))
            self.assertNotIn("ARGOS_PACKAGES_DIR", os.environ)
            models = root / "data" / "translation-models"
            package = models / "translate-zh_en-1_9"
            package.mkdir(parents=True)
            (package / "metadata.json").touch()
            self.assertEqual(platform_service.configure_translation_models(root), str(models))
            self.assertEqual(os.environ["ARGOS_PACKAGES_DIR"], str(models))
            os.environ["ARGOS_PACKAGES_DIR"] = str(root / "custom")
            self.assertEqual(platform_service.configure_translation_models(root), str(root / "custom"))

    def test_offline_translation_does_not_cache_transient_failures(self):
        with patch.object(material_translation, "_translate_with_model", side_effect=[RuntimeError("not ready"), "Reflective tape"]) as model:
            with self.assertLogs("app.material_translation", level="WARNING"):
                self.assertEqual(material_translation.offline_translate("回归反光胶带"), "")
            self.assertEqual(material_translation.offline_translate("回归反光胶带"), "Reflective tape")
            self.assertEqual(material_translation.offline_translate("回归反光胶带"), "Reflective tape")
            self.assertEqual(model.call_count, 2)

    def test_translation_model_warmup_starts_only_once_in_the_background(self):
        material_translation._TRANSLATION_PREWARM_STARTED = False
        try:
            with patch("app.material_translation.Thread") as thread_type:
                self.assertTrue(material_translation.start_offline_translation_warmup())
                self.assertFalse(material_translation.start_offline_translation_warmup())

            thread_type.assert_called_once()
            self.assertTrue(thread_type.call_args.kwargs["daemon"])
            thread_type.return_value.start.assert_called_once_with()
        finally:
            material_translation._TRANSLATION_PREWARM_STARTED = False

    def test_history_translation_uses_most_frequent_company_wording(self):
        session = make_session()
        add_material(session, "1.MEC.1.001", "伺服电机", "Servo motor", brand="米思米", brand_en="MISUMI")
        add_material(session, "1.MEC.1.002", "伺服电机", "Servo motor", brand="米思米", brand_en="MISUMI")
        add_material(session, "1.MEC.1.003", "伺服电机", "Server", brand="米思米", brand_en="Misumi")
        session.commit()

        machine_calls = []
        results = translate_material_items(
            session,
            [{"name": "伺服电机", "brand": "米思米"}],
            machine_translate=lambda text: machine_calls.append(text) or "fallback",
        )

        self.assertEqual(results[0]["product_name"], "Servo motor")
        self.assertEqual(results[0]["brand_en"], "MISUMI")
        self.assertEqual(results[0]["sources"]["product_name"], "history")
        self.assertEqual(results[0]["sources"]["brand_en"], "history")
        self.assertEqual(machine_calls, [])

    def test_missing_history_uses_offline_machine_translation(self):
        session = make_session()
        results = translate_material_items(
            session,
            [{"name": "新型安装支架", "product_desc": "表面喷砂处理", "brand": "SMC"}],
            machine_translate=lambda text: {
                "新型安装支架": "New mounting bracket",
                "表面喷砂处理": "Sandblasted surface",
            }[text],
        )

        self.assertEqual(results[0]["product_name"], "New mounting bracket")
        self.assertEqual(results[0]["product_desc_en"], "Sandblasted surface")
        self.assertEqual(results[0]["brand_en"], "SMC")
        self.assertEqual(results[0]["sources"]["product_name"], "offline")
        self.assertEqual(results[0]["sources"]["brand_en"], "original")

    def test_existing_english_values_are_preserved(self):
        session = make_session()
        results = translate_material_items(
            session,
            [{
                "name": "伺服电机",
                "product_name": "Custom servo name",
                "product_desc": "产品说明",
                "product_desc_en": "Approved description",
                "brand": "米思米",
                "brand_en": "Approved brand",
            }],
            machine_translate=lambda _text: self.fail("manual English must not be translated"),
        )

        self.assertEqual(results[0]["product_name"], "Custom servo name")
        self.assertEqual(results[0]["product_desc_en"], "Approved description")
        self.assertEqual(results[0]["brand_en"], "Approved brand")
        self.assertTrue(all(source == "provided" for source in results[0]["sources"].values()))

    def test_share_mode_allows_translation_endpoint(self):
        self.assertTrue(share_readonly_allowed("POST", "/api/translate/material-fields"))

    def test_batch_create_fills_missing_english_from_translation_memory(self):
        session = make_session()
        session.add(
            MaterialCategory(
                prefix="1.MEC.1",
                name="电机",
                full_name="原材料_机械类_电机",
                parent_prefix=None,
                level=3,
            )
        )
        add_material(
            session,
            "1.MEC.1.001",
            "伺服电机",
            "Servo motor",
            product_desc="工业伺服电机",
            product_desc_en="Industrial servo motor",
            brand="米思米",
            brand_en="MISUMI",
        )
        session.commit()

        result = batch_create_materials(
            BatchMaterialRequest(
                items=[MaterialCreateRequest(
                    code="1.MEC.1.002",
                    category_prefix="1.MEC.1",
                    name="伺服电机",
                    spec="MODEL-NEW",
                    product_desc="工业伺服电机",
                    brand="米思米",
                    unit="个",
                    force=True,
                )],
                force=True,
            ),
            session,
        )

        self.assertEqual(result["success"], 1)
        self.assertEqual(result["results"][0]["item"]["product_name"], "Servo motor")
        self.assertEqual(result["results"][0]["item"]["product_desc_en"], "Industrial servo motor")
        self.assertEqual(result["results"][0]["item"]["brand_en"], "MISUMI")


if __name__ == "__main__":
    unittest.main()
