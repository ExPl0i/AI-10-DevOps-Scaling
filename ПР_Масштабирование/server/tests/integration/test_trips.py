"""Сервис поездок с настоящими базой и Redis."""

from conftest import query

STREAM = "events:trips"


def test_create_and_read_trip(api, new_trip):
    trip = new_trip()
    assert trip["status"] == "active"
    assert api.get(f"/trips/{trip['id']}").json()["car_plate"] == "А001АА42"


def test_same_plate_is_409(api, new_trip):
    assert api.post("/cars", json={"plate": "А001АА42"}).status_code == 409


def test_trip_for_unknown_car_is_404(api):
    assert api.post("/trips", json={"car_id": 99}).status_code == 404


def test_idempotency_key_creates_one_trip(api, new_trip):
    first = new_trip()
    body, headers = {"car_id": first["car_id"]}, {"Idempotency-Key": "k-1"}
    created = api.post("/trips", json=body, headers=headers)
    repeated = api.post("/trips", json=body, headers=headers)
    assert (created.status_code, repeated.status_code) == (201, 200)
    assert created.json()["id"] == repeated.json()["id"]


def test_finish_publishes_one_event(api, new_trip, r):
    trip = new_trip()
    assert api.post(f"/trips/{trip['id']}/finish", json={"distance_km": 7.5}).status_code == 200
    assert api.post(f"/trips/{trip['id']}/finish", json={"distance_km": 7.5}).status_code == 409
    events = [fields for _, fields in r.xrange(STREAM)]
    assert len(events) == 1
    assert events[0]["type"] == "trip.finished"
    assert events[0]["distance_km"] == "7.5"


def test_trip_is_finished_even_without_redis(api, new_trip, monkeypatch):
    from common.events import redis_client
    from trips import routes
    monkeypatch.setattr(routes, "redis_events", redis_client("redis://127.0.0.1:1/0", timeout=0.2))
    trip = new_trip()
    assert api.post(f"/trips/{trip['id']}/finish", json={"distance_km": 1.0}).status_code == 200
    assert query("SELECT status FROM trips.trips WHERE id = %s", [trip["id"]])[0]["status"] == "finished"


def test_negative_distance_is_422(api, new_trip):
    assert api.post(f"/trips/{new_trip()['id']}/finish", json={"distance_km": -1}).status_code == 422
