def test_list_journals_requires_auth(client):
    r = client.get("/api/journals")
    assert r.status_code == 401


def test_create_and_list_journal(authed_client):
    r = authed_client.post(
        "/api/journals",
        json={"name": "Recepten", "description": "Wat ik eet", "color": "#FF9500", "entry_type": "photo"},
    )
    assert r.status_code == 201
    body = r.json()
    assert body["name"] == "Recepten"
    assert body["entry_count"] == 0

    r = authed_client.get("/api/journals")
    assert r.status_code == 200
    names = [j["name"] for j in r.json()]
    assert "Recepten" in names


def test_create_journal_rejects_bad_color(authed_client):
    r = authed_client.post("/api/journals", json={"name": "X", "color": "not-a-color"})
    assert r.status_code == 422


def test_update_journal(authed_client):
    created = authed_client.post("/api/journals", json={"name": "Oud", "color": "#007AFF"}).json()
    r = authed_client.patch(f"/api/journals/{created['id']}", json={"name": "Nieuw"})
    assert r.status_code == 200
    assert r.json()["name"] == "Nieuw"
    assert r.json()["color"] == "#007AFF"  # untouched fields survive a partial update


def test_journal_excluded_from_on_this_day_defaults_false_and_can_be_toggled(authed_client):
    created = authed_client.post("/api/journals", json={"name": "Gedachten", "color": "#007AFF"}).json()
    assert created["excluded_from_on_this_day"] is False

    r = authed_client.patch(
        f"/api/journals/{created['id']}", json={"excluded_from_on_this_day": True}
    )
    assert r.status_code == 200
    body = r.json()
    assert body["excluded_from_on_this_day"] is True
    assert body["name"] == "Gedachten"  # partial update, other fields untouched


def test_delete_journal(authed_client):
    created = authed_client.post("/api/journals", json={"name": "Weg", "color": "#007AFF"}).json()
    r = authed_client.delete(f"/api/journals/{created['id']}")
    assert r.status_code == 204
    assert authed_client.get(f"/api/journals/{created['id']}").status_code == 404


def test_get_unknown_journal_404(authed_client):
    assert authed_client.get("/api/journals/999999").status_code == 404
