import pytest

from netwatch import baseline, correlate, data, detect, readiness, scoring, thresholds


@pytest.fixture(scope="session")
def samples():
    data.DB_PATH.unlink(missing_ok=True)
    return data.load_samples()


@pytest.fixture(scope="session")
def findings(samples):
    _, found, extras = readiness.build_samples()
    return {f.problem: f for f in found}, extras


@pytest.fixture(scope="session")
def events(samples):
    return scoring.load_events()


@pytest.fixture(scope="session")
def alerts(samples):
    return thresholds.build_alerts(samples)


@pytest.fixture(scope="session")
def base_week(samples):
    return baseline.score(samples)


@pytest.fixture(scope="session")
def forest_week(samples):
    return detect.score(samples)


@pytest.fixture(scope="session")
def result(samples):
    return correlate.compare(samples)
