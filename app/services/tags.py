"""Hashtag support: `#word` anywhere in an entry's body becomes a tag.

Deliberately does NOT match a `#` followed by a space (that's a Markdown
heading, which is how Day One exports render entry titles) or a `#` glued to
the end of another word.
"""
import re

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.models import Entry, Tag

_TAG_RE = re.compile(r"(?<!\w)#([0-9A-Za-zÀ-ɏ_-]{1,60})")


def parse_tags(text: str | None) -> list[str]:
    """Ordered, de-duplicated, lower-cased tag names found in `text`."""
    if not text:
        return []
    seen: dict[str, None] = {}
    for match in _TAG_RE.finditer(text):
        seen.setdefault(match.group(1).lower(), None)
    return list(seen)


def sync_entry_tags(db: Session, entry: Entry, names: list[str]) -> None:
    """Make `entry.tags` exactly `names`, creating Tag rows as needed. Does not
    commit."""
    if not names:
        entry.tags = []
        return
    existing = {t.name: t for t in db.scalars(select(Tag).where(Tag.name.in_(names)))}
    tags = []
    for name in names:
        tag = existing.get(name)
        if tag is None:
            tag = Tag(name=name)
            db.add(tag)
            existing[name] = tag
        tags.append(tag)
    entry.tags = tags
