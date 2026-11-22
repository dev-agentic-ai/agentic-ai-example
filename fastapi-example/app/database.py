
from sqlmodel import SQLModel, create_engine, Session

DATABASE_URL = "sqlite:///./app.db"
engine = create_engine(DATABASE_URL, connect_args={"check_same_thread": False})

def create_db_and_tables():
    SQLModel.metadata.create_all(engine)

# Dependency injected into routes (similar to @PersistenceContext / Spring transaction)
def get_session():
    with Session(engine) as session:
        yield session
