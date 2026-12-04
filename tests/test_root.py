def test_root_says_what_this_server_is(client):
    response = client.get("/")

    assert response.status_code == 200
    assert "Journalens Server is running" in response.text
