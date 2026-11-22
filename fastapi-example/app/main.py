from contextlib import asynccontextmanager
from fastapi import FastAPI
# from database import create_db_and_tables
from app.routers import items
from app.database import create_db_and_tables, get_session
from app.models.item import Item

@asynccontextmanager
async def lifespan(app: FastAPI):
    # Runs once on startup (creates SQLite tables)
    create_db_and_tables()
    yield

app = FastAPI(title="My CRUD API", lifespan=lifespan)
app.include_router(items.router)
