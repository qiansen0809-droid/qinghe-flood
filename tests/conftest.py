import pytest
from scripts.model_session import model_session


@pytest.fixture(scope="session", autouse=True)
def model_endpoint():
    with model_session():
        yield
