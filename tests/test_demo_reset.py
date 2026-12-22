"""A demo reset clears only this workspace, after explicit confirmation."""

import asyncio
from concurrent.futures import ThreadPoolExecutor
from threading import Event

from fastapi.testclient import TestClient

from relay.web.app import create_app
from test_approval import NARROW, confirm, preview
from test_web import FixtureModel, ask


def test_reset_and_resume(tmp_path):
    path = tmp_path/"demo"
    with TestClient(create_app(path, FixtureModel)) as client:
        run = ask(client, "C101")
        assert client.post("/api/runs/"+run["run_id"]+"/note").status_code == 200
        draft = preview(client, run, NARROW)
        assert confirm(client, draft).status_code == 200
        ask(client, "Process open claims")
        ask(client, "C107. The filing date is wrong.")
        history = client.get("/api/runs").json()
        assert client.post("/api/reset", json={}).status_code == 422
        assert client.post("/api/reset", json={"confirm": "reset"},
                           headers={"origin":"https://other.example"}).status_code == 403
        assert client.get("/api/runs").json() == history
        assert client.post("/api/reset", json={"confirm": "reset"}).json() == {"reset":True, "version":"v1"}
        assert confirm(client, draft).status_code == 409
        assert client.get("/api/runs/"+run["run_id"]).status_code == 404
    with TestClient(create_app(path, FixtureModel)) as client:
        assert client.get("/api/rule").json()["version"] == "v1"
        assert not client.get("/api/runs").json()
        board = client.get("/api/claims").json()
        assert board["counts"]["pending"] == 15
        assert all(not row["disputes"] for row in board["rows"])
        assert ask(client, "C107")["status"] == "verified"


def test_reset_preserves_rehearsal_seed(tmp_path):
    with TestClient(create_app(tmp_path/"demo", FixtureModel, scenario="B")) as client:
        ask(client, "C105")
        assert client.post("/api/reset", json={"confirm":"reset"}).json()["version"] == "v2"
        assert client.get("/api/rule").json()["seeded"]
        assert not client.get("/api/runs").json()


def test_no_reset_during_inflight_review(tmp_path):
    started, release = Event(), Event()

    class Waiting(FixtureModel):
        async def generate(self, instructions, prompt, fields):
            started.set()
            assert await asyncio.to_thread(release.wait, 5)
            return await super().generate(instructions, prompt, fields)

    with TestClient(create_app(tmp_path/"demo", Waiting)) as client, ThreadPoolExecutor(1) as pool:
        result = pool.submit(ask, client, "C101")
        try:
            assert started.wait(5)
            assert client.post("/api/reset", json={"confirm":"reset"}).status_code == 409
        finally:
            release.set()
        assert result.result()["status"] == "verified"
        assert client.post("/api/reset", json={"confirm":"reset"}).status_code == 200
