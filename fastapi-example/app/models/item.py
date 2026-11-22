from typing import Optional
from sqlmodel import SQLModel, Field

# Shared fields
class ItemBase(SQLModel):
    name: str
    description: Optional[str] = None
    price: float

# Database Table (@Entity)
class Item(ItemBase, table=True):
    id: Optional[int] = Field(default=None, primary_key=True)

# Request DTO for POST
class ItemCreate(ItemBase):
    pass

# Request DTO for PATCH/PUT (all fields optional)
class ItemUpdate(SQLModel):
    name: Optional[str] = None
    description: Optional[str] = None
    price: Optional[float] = None
