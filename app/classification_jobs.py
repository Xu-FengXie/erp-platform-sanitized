from __future__ import annotations

from collections import defaultdict
from contextlib import contextmanager
import json
import logging
from pathlib import Path
import sqlite3
from threading import Event, Lock, Thread
import time
from typing import Any, Iterator
from uuid import uuid4

from sqlalchemy import Column, String, Table, insert, select, text
from sqlalchemy.orm import Session, sessionmaker

from app.category_knowledge import build_category_knowledge_card
from app.classification_review import capture_classification_review, classification_review_fingerprint
from app.database import Base, DATA_DIR, SessionLocal
from app.models import MaterialCategory


LOGGER = logging.getLogger("platform.classification_jobs")
receipts = Table(
    "classification_job_receipts", Base.metadata,
    Column("job_id", String(32), primary_key=True),
)


class ClassificationJobs:
    """Persist bookkeeping away from the database used by the user-facing query."""

    def __init__(self, path: Path, sessions: sessionmaker[Session]):
        self.path = path
        self.sessions = sessions
        self._stop = Event()
        self._lock = Lock()
        self._thread: Thread | None = None
        self._initialized = False

    @contextmanager
    def _connect(self) -> Iterator[sqlite3.Connection]:
        db = sqlite3.connect(self.path, timeout=0.75)
        db.row_factory = sqlite3.Row
        try:
            with db:
                yield db
        finally:
            db.close()

    def initialize(self) -> None:
        with self._lock:
            if self._initialized:
                return
            with self._connect() as db:
                db.execute("PRAGMA journal_mode=WAL")
                db.execute("""CREATE TABLE IF NOT EXISTS jobs (
                    seq INTEGER PRIMARY KEY, job_id TEXT UNIQUE NOT NULL,
                    kind TEXT NOT NULL, group_key TEXT NOT NULL, body TEXT NOT NULL,
                    available_at REAL NOT NULL, attempts INTEGER NOT NULL DEFAULT 0
                )""")
                db.execute("CREATE INDEX IF NOT EXISTS jobs_group ON jobs(kind, group_key, seq)")
            self._initialized = True

    def _enqueue(self, kind: str, key: str, body: dict[str, Any]) -> None:
        self.initialize()
        encoded = json.dumps(body, ensure_ascii=False, separators=(",", ":"), default=str)
        with self._connect() as db:
            db.execute(
                "INSERT INTO jobs(job_id,kind,group_key,body,available_at) VALUES(?,?,?,?,?)",
                (uuid4().hex, kind, key, encoded, time.time()),
            )

    def enqueue_review(self, payload: Any, result: dict[str, Any], source: str) -> bool:
        key = classification_review_fingerprint(payload)
        if not key:
            return False
        fields = ("recommended_category", "confidence", "decision", "candidates", "hierarchy", "search")
        self._enqueue("review", key, {
            "payload": payload.model_dump(),
            "result": {field: result.get(field) for field in fields},
            "source": source,
        })
        return True

    def enqueue_knowledge(self, prefix: str) -> None:
        self._enqueue("knowledge", prefix, {})

    def status(self) -> dict[str, int]:
        self.initialize()
        with self._connect() as db:
            pending, retrying = db.execute("SELECT COUNT(*), COUNT(NULLIF(attempts, 0)) FROM jobs").fetchone()
        return {"pending": pending, "retrying": retrying}

    def _apply(self, kind: str, key: str, jobs: list[sqlite3.Row]) -> None:
        ids = [job["job_id"] for job in jobs]
        with self.sessions() as session:
            if kind == "review":
                session.execute(text("BEGIN IMMEDIATE"))
            applied = set(session.scalars(select(receipts.c.job_id).where(receipts.c.job_id.in_(ids))))
            remaining = [job for job in jobs if job["job_id"] not in applied]
            if not remaining:
                return
            if kind == "review":
                data = json.loads(remaining[-1]["body"])
                capture_classification_review(session, data["payload"], data["result"], data["source"],
                                              occurrences=len(remaining))
            elif kind == "knowledge":
                if session.scalar(select(MaterialCategory.id).where(MaterialCategory.prefix == key)) is not None:
                    build_category_knowledge_card(session, key)
            else:
                raise ValueError("Unrecognized classification job")
            # A receipt and its effect commit together; a crash before queue ack is safe to replay.
            session.execute(insert(receipts), [{"job_id": job["job_id"]} for job in remaining])
            session.commit()

    def _ack(self, jobs: list[sqlite3.Row]) -> None:
        with self._connect() as db:
            db.executemany("DELETE FROM jobs WHERE job_id=?", [(job["job_id"],) for job in jobs])

    def drain(self) -> int:
        self.initialize()
        with self._connect() as db:
            now = time.time()
            batch = db.execute("""
                SELECT j.* FROM jobs j WHERE j.available_at<=?
                  AND NOT EXISTS (
                    SELECT 1 FROM jobs older
                    WHERE older.kind=j.kind AND older.group_key=j.group_key
                      AND older.seq<j.seq AND older.available_at>?
                  )
                ORDER BY j.seq LIMIT 60
            """, (now, now)).fetchall()
        grouped: dict[tuple[str, str], list[sqlite3.Row]] = defaultdict(list)
        for job in batch:
            grouped[job["kind"], job["group_key"]].append(job)
        done = 0
        for (kind, key), jobs in grouped.items():
            try:
                self._apply(kind, key, jobs)
            except Exception as exc:
                LOGGER.warning("Classification job deferred kind=%s failure=%s", kind, type(exc).__name__)
                retry_at = time.time() + min(300, 2 ** min(max(job["attempts"] for job in jobs) + 1, 9))
                with self._connect() as db:
                    db.executemany(
                        "UPDATE jobs SET attempts=attempts+1,available_at=? WHERE job_id=?",
                        [(retry_at, job["job_id"]) for job in jobs],
                    )
            else:
                self._ack(jobs)
                done += len(jobs)
        return done

    def start(self) -> None:
        with self._lock:
            if self._thread is not None and self._thread.is_alive():
                return
            self._stop.clear()
            self._thread = Thread(target=self._run, name="classification-job-worker", daemon=True)
            self._thread.start()

    def _run(self) -> None:
        while not self._stop.wait(1):
            try:
                self.drain()
            except (OSError, sqlite3.Error) as exc:
                LOGGER.error("Classification queue unavailable failure=%s", type(exc).__name__)

    def stop(self) -> None:
        self._stop.set()


classification_jobs = ClassificationJobs(DATA_DIR / "classification_jobs.sqlite", SessionLocal)
