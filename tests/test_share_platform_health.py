from __future__ import annotations

import unittest
import asyncio
import threading
from unittest.mock import patch

import anyio
import httpx
from fastapi import FastAPI
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker
from sqlalchemy.pool import StaticPool

from app.database import get_session
from app.main import app, share_readonly_allowed
from app.platform_health import install_platform_health


class SharePlatformHealthTests(unittest.TestCase):
    def setUp(self):
        self.engine = create_engine("sqlite://", connect_args={"check_same_thread": False}, poolclass=StaticPool)
        self.session = sessionmaker(bind=self.engine)()
        app.dependency_overrides[get_session] = lambda: self.session
        app.state.platform_ready = True
        self.client = TestClient(app)

    def tearDown(self):
        app.dependency_overrides.clear()
        self.session.close()
        self.engine.dispose()
        app.state.platform_ready = False

    def test_share_mode_allows_only_read_health_checks(self):
        for path in ("/health/live", "/health/ready"):
            self.assertTrue(share_readonly_allowed("GET", path))
            self.assertFalse(share_readonly_allowed("POST", path))

    def test_liveness_does_not_open_database(self):
        with patch.object(self.session, "execute", side_effect=AssertionError("liveness accessed database")):
            response = self.client.get("/health/live")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "ok")
        self.assertGreaterEqual(response.json()["uptime_seconds"], 0)

    def test_readiness_reports_initializing_then_ready(self):
        app.state.platform_ready = False
        response = self.client.get("/health/ready")
        self.assertEqual(response.status_code, 503)
        self.assertEqual(response.json()["status"], "initializing")
        app.state.platform_ready = True
        response = self.client.get("/health/ready")
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["status"], "ready")

    def test_database_problem_is_unready_but_process_stays_alive(self):
        with patch.object(self.session, "execute", side_effect=RuntimeError("C:/private/database detail")):
            response = self.client.get("/health/ready")
        self.assertEqual(response.status_code, 503)
        self.assertNotIn("private", response.text)
        self.assertEqual(self.client.get("/health/live").status_code, 200)

    def test_request_trace_is_available_without_exposing_query_values(self):
        response = self.client.get("/health/live?private=person", headers={"X-Request-ID": "client-id\tinvalid"})
        self.assertIn("x-request-id", response.headers)
        self.assertIn("x-response-time-ms", response.headers)
        self.assertNotIn("\t", response.headers["x-request-id"])
        self.assertEqual(response.headers["cache-control"], "no-store")


class LivenessCapacityTests(unittest.IsolatedAsyncioTestCase):
    async def test_liveness_remains_responsive_when_business_thread_pool_is_busy(self):
        isolated = FastAPI()
        install_platform_health(isolated)
        limiter = anyio.to_thread.current_default_thread_limiter()
        previous = limiter.total_tokens
        limiter.total_tokens = 1
        started = asyncio.Event()
        release = threading.Event()
        loop = asyncio.get_running_loop()

        def busy_query():
            loop.call_soon_threadsafe(started.set)
            release.wait(3)

        worker = asyncio.create_task(anyio.to_thread.run_sync(busy_query))
        try:
            await started.wait()
            async with httpx.AsyncClient(transport=httpx.ASGITransport(app=isolated), base_url="http://health.test") as client:
                response = await asyncio.wait_for(client.get("/health/live"), timeout=0.5)
            self.assertEqual(response.status_code, 200)
            self.assertEqual(response.json()["status"], "ok")
        finally:
            release.set()
            await worker
            limiter.total_tokens = previous


if __name__ == "__main__":
    unittest.main()
