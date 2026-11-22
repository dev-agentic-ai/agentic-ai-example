import pytest
from fastapi.testclient import TestClient
from sqlmodel import SQLModel, Session, create_engine
from sqlmodel.pool import StaticPool

from app.main import app
from app.database import get_session


# 1. Create an in-memory SQLite database (just like H2 in Spring Boot)
@pytest.fixture(name="session")
def session_fixture():
    engine = create_engine(
        "sqlite://",
        connect_args={"check_same_thread": False},
        poolclass=StaticPool,  # Keeps the same in-memory DB across threads
    )
    SQLModel.metadata.create_all(engine)
    with Session(engine) as session:
        yield session


# 2. Override FastAPI's get_session dependency with our test session
@pytest.fixture(name="client")
def client_fixture(session: Session):
    def get_session_override():
        return session

    app.dependency_overrides[get_session] = get_session_override
    client = TestClient(app)
    yield client
    app.dependency_overrides.clear()  # Clean up after test finishes
