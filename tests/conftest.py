"""Filing-only data for cases that predate the arrival of linked evidence."""

from shutil import copytree, ignore_patterns

import pytest

from relay.fixtures import DATA


@pytest.fixture
def unlinked_data(tmp_path):
    return copytree(DATA, tmp_path / "filing-only", ignore=ignore_patterns("investigation"))


@pytest.fixture
def filing_client(tmp_path, unlinked_data):
    from fastapi.testclient import TestClient
    from relay.web.app import create_app
    from test_web import FixtureModel

    with TestClient(create_app(tmp_path/"filing.db", FixtureModel, directory=unlinked_data)) as client:
        yield client
