"""
Tests for the restocking endpoints: budget-based recommendations and submitted orders.
"""


class TestRestockRecommendations:
    def test_zero_budget_recommends_nothing(self, client):
        response = client.get("/api/restocking/recommendations?budget=0")
        assert response.status_code == 200
        data = response.json()
        assert data["items"] == []
        assert data["total_cost"] == 0
        assert data["remaining_budget"] == 0
        # The slider maximum is still reported so the UI can size the slider
        assert data["max_useful_budget"] > 0

    def test_negative_budget_rejected(self, client):
        response = client.get("/api/restocking/recommendations?budget=-1")
        assert response.status_code == 422

    def test_total_never_exceeds_budget(self, client):
        for budget in (100, 1000, 5000, 20000):
            data = client.get(f"/api/restocking/recommendations?budget={budget}").json()
            assert data["total_cost"] <= budget
            assert data["remaining_budget"] == round(budget - data["total_cost"], 2)
            assert data["total_cost"] == round(sum(i["line_total"] for i in data["items"]), 2)

    def test_max_budget_covers_every_shortfall(self, client):
        max_budget = client.get("/api/restocking/recommendations").json()["max_useful_budget"]
        data = client.get(f"/api/restocking/recommendations?budget={max_budget}").json()
        assert data["items"], "expected at least one item with a shortfall"
        for item in data["items"]:
            assert item["quantity"] == item["shortfall"]
        assert data["remaining_budget"] == 0 or data["remaining_budget"] < 0.01

    def test_increasing_trend_ranked_first(self, client):
        max_budget = client.get("/api/restocking/recommendations").json()["max_useful_budget"]
        items = client.get(f"/api/restocking/recommendations?budget={max_budget}").json()["items"]
        trends = [i["trend"] for i in items]
        priority = {"increasing": 0, "stable": 1, "decreasing": 2}
        assert trends == sorted(trends, key=lambda t: priority[t])

    def test_item_fields(self, client):
        items = client.get("/api/restocking/recommendations?budget=100000").json()["items"]
        for item in items:
            for field in ("sku", "name", "trend", "shortfall", "quantity", "unit_cost", "line_total", "lead_time_days"):
                assert field in item
            assert item["quantity"] > 0
            assert item["lead_time_days"] > 0

    def test_partial_quantity_when_budget_is_tight(self, client):
        # Small budget: the top-priority item should be bought partially, not skipped
        data = client.get("/api/restocking/recommendations?budget=500").json()
        assert data["items"]
        assert any(i["quantity"] < i["shortfall"] for i in data["items"])


class TestRestockOrders:
    def test_create_order_computes_cost_and_lead_time(self, client):
        # Prices and lead times come from inventory (WDG-001: $24.99 / 10 days, MTR-304: $289.00 / 21 days)
        response = client.post("/api/restocking/orders", json={
            "items": [{"sku": "WDG-001", "quantity": 10}, {"sku": "MTR-304", "quantity": 2}]
        })
        assert response.status_code == 201
        order = response.json()
        assert order["status"] == "Submitted"
        assert order["order_number"].startswith("RST-")
        assert order["lead_time_days"] == 21  # slowest item decides
        assert order["total_cost"] == round(10 * 24.99 + 2 * 289.00, 2)
        assert len(order["items"]) == 2

    def test_created_order_is_listed_newest_first(self, client):
        client.post("/api/restocking/orders", json={"items": [{"sku": "WDG-001", "quantity": 1}]})
        client.post("/api/restocking/orders", json={"items": [{"sku": "GSK-203", "quantity": 1}]})
        orders = client.get("/api/restocking/orders").json()
        assert [o["items"][0]["sku"] for o in orders] == ["GSK-203", "WDG-001"]

    def test_no_orders_initially(self, client):
        assert client.get("/api/restocking/orders").json() == []

    def test_empty_order_rejected(self, client):
        assert client.post("/api/restocking/orders", json={"items": []}).status_code == 400

    def test_invalid_quantity_rejected(self, client):
        response = client.post("/api/restocking/orders", json={"items": [{"sku": "WDG-001", "quantity": 0}]})
        assert response.status_code == 400

    def test_unknown_sku_rejected(self, client):
        response = client.post("/api/restocking/orders", json={"items": [{"sku": "NOPE-999", "quantity": 1}]})
        assert response.status_code == 400

    def test_duplicate_sku_rejected(self, client):
        response = client.post("/api/restocking/orders", json={
            "items": [{"sku": "WDG-001", "quantity": 1}, {"sku": "WDG-001", "quantity": 2}]
        })
        assert response.status_code == 400

    def test_orders_do_not_leak_into_customer_orders(self, client):
        before = len(client.get("/api/orders").json())
        client.post("/api/restocking/orders", json={"items": [{"sku": "WDG-001", "quantity": 1}]})
        assert len(client.get("/api/orders").json()) == before
