import pytest

from optics import explain, seed, train
from optics.common import DB_PATH
from optics.data import load_panel
from optics.features import build


@pytest.fixture(scope="session", autouse=True)
def database():
    """Rebuild the sample data once, so every test sees the same fleet."""
    seed.build(DB_PATH)
    panel = load_panel()
    explain.save(explain.rank_fleet(build(panel), panel))


@pytest.fixture(scope="session")
def panel():
    return load_panel()


@pytest.fixture(scope="session")
def evaluation():
    return train.evaluate()
