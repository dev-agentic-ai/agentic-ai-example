from fastapi.testclient import TestClient


def test_create_item(client: TestClient):
    response = client.post(
        "/items/",
        json={"name": "Mechanical Keyboard", "description": "Tactile", "price": 4500.0},
    )
    data = response.json()

    assert response.status_code == 201
    assert data["name"] == "Mechanical Keyboard"
    assert data["price"] == 4500.0
    assert data["id"] is not None


def test_read_items(client: TestClient):
    # Arrange: Create two items first
    client.post("/items/", json={"name": "Mouse", "price": 1200.0})
    client.post("/items/", json={"name": "Monitor", "price": 18000.0})

    # Act
    response = client.get("/items/")
    data = response.json()

    # Assert
    assert response.status_code == 200
    assert len(data) == 2
    assert data[0]["name"] == "Mouse"


def test_read_item_not_found(client: TestClient):
    response = client.get("/items/999")
    assert response.status_code == 404
    assert response.json()["detail"] == "Item not found"


def test_update_item(client: TestClient):
    # Create an item
    create_res = client.post("/items/", json={"name": "Laptop", "price": 75000.0})
    item_id = create_res.json()["id"]

    # Partial update (PATCH)
    update_res = client.patch(f"/items/{item_id}", json={"price": 70000.0})
    data = update_res.json()

    assert update_res.status_code == 200
    assert data["name"] == "Laptop"   # Unchanged field preserved
    assert data["price"] == 70000.0   # Updated field changed


def test_delete_item(client: TestClient):
    create_res = client.post("/items/", json={"name": "USB Cable", "price": 300.0})
    item_id = create_res.json()["id"]

    # Delete
    delete_res = client.delete(f"/items/{item_id}")
    assert delete_res.status_code == 204

    # Verify it is gone
    get_res = client.get(f"/items/{item_id}")
    assert get_res.status_code == 404
