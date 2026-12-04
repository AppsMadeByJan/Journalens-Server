from app.models import Location
from app.services.locations import location_alias_ids


def _make_location(db_session, **overrides) -> Location:
    defaults = dict(latitude=52.0, longitude=5.0, display_name="Ergens")
    defaults.update(overrides)
    loc = Location(**defaults)
    db_session.add(loc)
    db_session.commit()
    db_session.refresh(loc)
    return loc


def test_location_alias_ids_includes_only_itself_when_nothing_merged(db_session):
    solo = _make_location(db_session, display_name="Alleen")
    assert location_alias_ids(db_session, solo.id) == {solo.id}


def test_location_alias_ids_includes_direct_alias(db_session):
    canonical = _make_location(db_session, display_name="Café")
    alias = _make_location(db_session, display_name="Café ingang", merged_into_id=canonical.id)

    assert location_alias_ids(db_session, canonical.id) == {canonical.id, alias.id}


def test_location_alias_ids_follows_multi_hop_chains(db_session):
    canonical = _make_location(db_session, display_name="Plein")
    alias_a = _make_location(db_session, display_name="Plein noord", merged_into_id=canonical.id)
    alias_b = _make_location(db_session, display_name="Plein oud", merged_into_id=alias_a.id)

    assert location_alias_ids(db_session, canonical.id) == {canonical.id, alias_a.id, alias_b.id}
