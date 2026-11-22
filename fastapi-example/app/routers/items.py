from fastapi import APIRouter, Depends, HTTPException, status
from sqlmodel import Session, select
from app.database import get_session
from app.models.item import Item, ItemCreate, ItemUpdate

router = APIRouter(prefix="/items", tags=["Items"])

# CREATE
@router.post("/", response_model=Item, status_code=status.HTTP_201_CREATED)
def create_item(item_in: ItemCreate, session: Session = Depends(get_session)):
    db_item = Item.model_validate(item_in)
    session.add(db_item)
    session.commit()
    session.refresh(db_item)
    return db_item

# READ ALL
@router.get("/", response_model=list[Item])
def read_items(skip: int = 0, limit: int = 10, session: Session = Depends(get_session)):
    items = session.exec(select(Item).offset(skip).limit(limit)).all()
    return items

# READ ONE
@router.get("/{item_id}", response_model=Item)
def read_item(item_id: int, session: Session = Depends(get_session)):
    item = session.get(Item, item_id)
    if not item:
        raise HTTPException(status_code=404, detail="Item not found")
    return item

# UPDATE (Partial)
@router.patch("/{item_id}", response_model=Item)
def update_item(item_id: int, item_in: ItemUpdate, session: Session = Depends(get_session)):
    db_item = session.get(Item, item_id)
    if not db_item:
        raise HTTPException(status_code=404, detail="Item not found")
    
    # Only update fields that were actually sent in the request
    update_data = item_in.model_dump(exclude_unset=True)
    db_item.sqlmodel_update(update_data)
    
    session.add(db_item)
    session.commit()
    session.refresh(db_item)
    return db_item

# DELETE
@router.delete("/{item_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_item(item_id: int, session: Session = Depends(get_session)):
    db_item = session.get(Item, item_id)
    if not db_item:
        raise HTTPException(status_code=404, detail="Item not found")
    session.delete(db_item)
    session.commit()
