import sqlite3
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

from app import main
from app.classification_jobs import ClassificationJobs
from app.database import Base
from app.models import MaterialClassificationReview


class ClassificationJobsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        root = Path(self.temp.name)
        self.engine = create_engine(f"sqlite:///{(root / 'main.sqlite').as_posix()}", connect_args={"timeout": 0.05})
        self.addCleanup(self.engine.dispose)
        Base.metadata.create_all(self.engine)
        self.sessions = sessionmaker(bind=self.engine)
        self.queue = ClassificationJobs(root / "jobs.sqlite", self.sessions)
        self.queue.initialize()
        self.payload = main.MaterialClassificationRequest(name="Bearing", spec="6204")
        self.result = {"confidence": {"percent": 81}, "recommended_category": {"prefix": "1.MEC"}}

    def test_classification_returns_while_main_database_write_is_locked(self):
        with self.sessions() as writer, self.sessions() as reader, (
            patch.object(main, "classification_jobs", self.queue)
        ), patch.object(main, "material_intelligent_classification_data", return_value=self.result.copy()):
            writer.connection().exec_driver_sql("BEGIN IMMEDIATE")
            result = main.classify_material(self.payload, reader)
            self.assertEqual(result["review_status"], "queued")
            self.assertIsNone(reader.scalar(select(MaterialClassificationReview)))
        self.assertEqual(self.queue.status()["pending"], 1)
        self.queue.drain()
        with self.sessions() as reader:
            self.assertEqual(reader.scalar(select(MaterialClassificationReview)).occurrence_count, 1)

    def test_concurrent_review_jobs_survive_restart_and_coalesce(self):
        def enqueue(index):
            self.queue.enqueue_review(self.payload, {"confidence": {"percent": index}}, "test")

        with ThreadPoolExecutor(max_workers=10) as pool:
            list(pool.map(enqueue, range(20)))
        restarted = ClassificationJobs(self.queue.path, self.sessions)
        self.assertEqual(restarted.status()["pending"], 20)
        restarted.drain()
        with self.sessions() as reader:
            [row] = reader.scalars(select(MaterialClassificationReview)).all()
            self.assertEqual(row.occurrence_count, 20)
        self.assertEqual(restarted.status()["pending"], 0)

    def test_main_commit_followed_by_queue_ack_failure_does_not_duplicate_review(self):
        self.queue.enqueue_review(self.payload, self.result, "test")
        with patch.object(self.queue, "_ack", side_effect=sqlite3.OperationalError("unavailable")):
            with self.assertRaises(sqlite3.OperationalError):
                self.queue.drain()
        self.queue.drain()
        with self.sessions() as reader:
            self.assertEqual(reader.scalar(select(MaterialClassificationReview)).occurrence_count, 1)
        self.assertEqual(self.queue.status()["pending"], 0)

    def test_failed_main_write_retains_job_for_retry(self):
        self.queue.enqueue_review(self.payload, self.result, "test")
        with self.sessions() as writer:
            writer.connection().exec_driver_sql("BEGIN IMMEDIATE")
            self.queue.drain()
        self.assertEqual(self.queue.status(), {"pending": 1, "retrying": 1})
        with closing(sqlite3.connect(self.queue.path)) as db, db:
            db.execute("update jobs set available_at=0")
        self.queue.drain()
        self.assertEqual(self.queue.status(), {"pending": 0, "retrying": 0})
