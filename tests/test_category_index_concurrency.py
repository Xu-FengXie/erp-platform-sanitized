from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
from time import sleep
from unittest import TestCase
from unittest.mock import patch

from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from app import category_knowledge
from app.database import Base
from app.models import MaterialCategoryKnowledgeCard


class CategoryIndexConcurrencyTests(TestCase):
    def test_parallel_cache_misses_build_one_index(self):
        with TemporaryDirectory() as tmp:
            engine = create_engine(f"sqlite:///{(Path(tmp) / 'category.sqlite').as_posix()}")
            try:
                Base.metadata.create_all(engine)
                with Session(engine) as session:
                    session.add(MaterialCategoryKnowledgeCard(category_prefix="A", category_name="Bearing", terminal=1, active=1))
                    session.commit()
                category_knowledge.invalidate_knowledge_index()
                barrier = Barrier(5)
                original = category_knowledge._character_features

                def delayed(value):
                    sleep(0.06)
                    return original(value)

                def warm(_):
                    with Session(engine) as session:
                        barrier.wait(5)
                        return category_knowledge.warm_category_knowledge_index(session)["indexed_count"]

                with patch.object(category_knowledge, "_character_features", side_effect=delayed) as features:
                    with ThreadPoolExecutor(max_workers=5) as pool:
                        self.assertEqual(list(pool.map(warm, range(5))), [1] * 5)
                    self.assertEqual(features.call_count, 1)
            finally:
                engine.dispose()
