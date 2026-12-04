from app.services.tags import parse_tags


def test_parse_tags_extracts_hashtags_lowercased_deduped_ordered():
    assert parse_tags("Een #Vakantie met #zon en nog meer #zon en #vakantie") == ["vakantie", "zon"]


def test_parse_tags_ignores_markdown_headings_and_glued_hashes():
    # Day One exports render the title as a Markdown H1 ("# Titel").
    assert parse_tags("# Goedemorgen\n\nEen mooie #ochtend, maar niet a#b of C#") == ["ochtend"]


def test_parse_tags_allows_unicode_letters_digits_dash_underscore():
    assert parse_tags("#café #2024 #op-reis #met_wie") == ["café", "2024", "op-reis", "met_wie"]


def test_create_entry_stores_tags_from_body(authed_client, text_journal):
    r = authed_client.post(
        "/api/entries",
        data={"journal_id": str(text_journal.id), "title": "T", "body": "Fijn weekend #weekend #rust"},
    )
    assert r.status_code == 201
    assert r.json()["entry"]["tags"] == ["rust", "weekend"]


def test_update_entry_resyncs_tags_when_body_changes(authed_client, text_journal):
    created = authed_client.post(
        "/api/entries", data={"journal_id": str(text_journal.id), "title": "T", "body": "#een #twee"}
    ).json()["entry"]

    r = authed_client.patch(f"/api/entries/{created['id']}", json={"body": "alleen nog #twee"})
    assert r.status_code == 200
    assert r.json()["tags"] == ["twee"]


def test_list_entries_filtered_by_tag(authed_client, text_journal):
    a = authed_client.post(
        "/api/entries", data={"journal_id": str(text_journal.id), "title": "A", "body": "#reis"}
    ).json()["entry"]
    authed_client.post(
        "/api/entries", data={"journal_id": str(text_journal.id), "title": "B", "body": "geen tag"}
    )

    got = authed_client.get("/api/entries", params={"tag": "Reis"}).json()  # case-insensitive
    assert [e["id"] for e in got] == [a["id"]]


def test_tags_endpoint_lists_names_with_counts(authed_client, text_journal):
    authed_client.post(
        "/api/entries", data={"journal_id": str(text_journal.id), "title": "A", "body": "#veel #veel? #eenmalig"}
    )
    authed_client.post(
        "/api/entries", data={"journal_id": str(text_journal.id), "title": "B", "body": "#veel"}
    )

    tags = {t["name"]: t["entry_count"] for t in authed_client.get("/api/tags").json()}
    assert tags == {"veel": 2, "eenmalig": 1}
