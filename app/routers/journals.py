from fastapi import APIRouter, Depends, HTTPException, status
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.deps import get_current_user, get_db
from app.models import Entry, Journal
from app.schemas import JournalCreate, JournalOut, JournalUpdate

router = APIRouter(prefix="/api/journals", tags=["journals"], dependencies=[Depends(get_current_user)])


def _to_out(db: Session, journal: Journal) -> JournalOut:
    count = db.scalar(select(func.count()).select_from(Entry).where(Entry.journal_id == journal.id)) or 0
    return JournalOut(
        id=journal.id,
        name=journal.name,
        description=journal.description,
        color=journal.color,
        icon=journal.icon,
        entry_type=journal.entry_type,
        sort_order=journal.sort_order,
        excluded_from_on_this_day=journal.excluded_from_on_this_day,
        entry_count=count,
    )


@router.get("", response_model=list[JournalOut])
def list_journals(db: Session = Depends(get_db)) -> list[JournalOut]:
    journals = db.scalars(select(Journal).order_by(Journal.sort_order, Journal.name)).all()
    return [_to_out(db, j) for j in journals]


@router.post("", response_model=JournalOut, status_code=status.HTTP_201_CREATED)
def create_journal(body: JournalCreate, db: Session = Depends(get_db)) -> JournalOut:
    journal = Journal(**body.model_dump())
    db.add(journal)
    db.commit()
    db.refresh(journal)
    return _to_out(db, journal)


def _get_journal_or_404(db: Session, journal_id: int) -> Journal:
    journal = db.get(Journal, journal_id)
    if journal is None:
        raise HTTPException(status_code=status.HTTP_404_NOT_FOUND, detail="Dagboek niet gevonden")
    return journal


@router.get("/{journal_id}", response_model=JournalOut)
def get_journal(journal_id: int, db: Session = Depends(get_db)) -> JournalOut:
    return _to_out(db, _get_journal_or_404(db, journal_id))


@router.patch("/{journal_id}", response_model=JournalOut)
def update_journal(journal_id: int, body: JournalUpdate, db: Session = Depends(get_db)) -> JournalOut:
    journal = _get_journal_or_404(db, journal_id)
    for field, value in body.model_dump(exclude_unset=True).items():
        setattr(journal, field, value)
    db.add(journal)
    db.commit()
    db.refresh(journal)
    return _to_out(db, journal)


@router.delete("/{journal_id}", status_code=status.HTTP_204_NO_CONTENT)
def delete_journal(journal_id: int, db: Session = Depends(get_db)) -> None:
    journal = _get_journal_or_404(db, journal_id)
    db.delete(journal)  # cascades to entries/photos, see models.py relationship config
    db.commit()
