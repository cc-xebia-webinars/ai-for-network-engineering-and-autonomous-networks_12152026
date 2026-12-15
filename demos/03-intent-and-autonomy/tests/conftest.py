import pytest

from ibn import compile as compiler
from ibn import deploy, drift, paths
from ibn.intent import load_intent


@pytest.fixture
def workdir(tmp_path, monkeypatch):
    """Send every generated file to a temporary folder so tests never touch the real build."""
    monkeypatch.setattr(paths, "BUILD_DIR", tmp_path / "build" / "configs")
    monkeypatch.setattr(paths, "DB_PATH", tmp_path / "data" / "network.db")
    monkeypatch.setattr(paths, "AUDIT_PATH", tmp_path / "data" / "audit.jsonl")
    return tmp_path


@pytest.fixture
def intent():
    return load_intent()


@pytest.fixture
def compiled(workdir, intent):
    configs = compiler.render_all(intent)
    compiler.write_configs(configs, paths.BUILD_DIR)
    return configs


@pytest.fixture
def deployed(compiled):
    deploy.deploy()


@pytest.fixture
def drifted(deployed):
    return drift.apply_drift()
