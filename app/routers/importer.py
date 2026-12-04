"""Day One import: upload starts a background job, poll its status while it
runs. See app/services/dayone_import.py for the mapping + resumability."""
from __future__ import annotations

import shutil

from fastapi import APIRouter, BackgroundTasks, Depends, File, Form, HTTPException, UploadFile, status
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.config import get_settings
from app.deps import get_current_user, get_db, get_session_factory
from app.models import Entry, ImportJob, Journal
from app.schemas import ImportJobOut
from app.services.dayone_import import run_import_job, run_json_import_job

router = APIRouter(prefix="/api/import", tags=["import"], dependencies=[Depends(get_current_user)])


@router.post("/dayone", response_model=ImportJobOut, status_code=status.HTTP_202_ACCEPTED)
def start_dayone_import(
    background_tasks: BackgroundTasks,
    journal_id: int = Form(...),
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    session_factory: sessionmaker = Depends(get_session_factory),
) -> ImportJob:
    if db.get(Journal, journal_id) is None:
        raise HTTPException(status_code=404, detail="Dagboek niet gevonden")

    settings = get_settings()
    settings.import_staging_dir.mkdir(parents=True, exist_ok=True)

    job = ImportJob(journal_id=journal_id, source_filename=file.filename or "export.zip", status="pending")
    db.add(job)
    db.commit()
    db.refresh(job)

    zip_path = settings.import_staging_dir / f"{job.id}.zip"
    with open(zip_path, "wb") as fh:
        shutil.copyfileobj(file.file, fh)

    background_tasks.add_task(run_import_job, job.id, zip_path, session_factory)
    return job


@router.post("/dayone/json", response_model=ImportJobOut, status_code=status.HTTP_202_ACCEPTED)
def start_dayone_json_import(
    background_tasks: BackgroundTasks,
    journal_id: int = Form(...),
    file: UploadFile = File(...),
    db: Session = Depends(get_db),
    session_factory: sessionmaker = Depends(get_session_factory),
) -> ImportJob:
    """JSON-only mode: only the (small) JSON export travels over HTTP —
    photos must already sit on the server under
    settings.import_data_dir (photos/<md5>.<ext>, the same layout Day One's
    own zip export uses), placed there directly (e.g. a file share) rather
    than through the app. Sidesteps any reverse-proxy body-size limit on a
    multi-GB photo library."""
    if db.get(Journal, journal_id) is None:
        raise HTTPException(status_code=404, detail="Dagboek niet gevonden")

    settings = get_settings()
    settings.import_staging_dir.mkdir(parents=True, exist_ok=True)

    job = ImportJob(journal_id=journal_id, source_filename=file.filename or "export.json", status="pending")
    db.add(job)
    db.commit()
    db.refresh(job)

    json_path = settings.import_staging_dir / f"{job.id}.json"
    with open(json_path, "wb") as fh:
        shutil.copyfileobj(file.file, fh)

    background_tasks.add_task(run_json_import_job, job.id, json_path, settings.import_data_dir, session_factory)
    return job


@router.get("", response_model=list[ImportJobOut])
def list_import_jobs(db: Session = Depends(get_db)) -> list[ImportJob]:
    return list(db.scalars(select(ImportJob).order_by(ImportJob.created_at.desc())).all())


@router.get("/ids", response_model=list[str])
def list_import_ids(db: Session = Depends(get_db)) -> list[str]:
    """What's already imported, so the app can skip it."""
    return list(db.scalars(select(Entry.day_one_uuid).where(Entry.day_one_uuid.is_not(None))).all())


@router.get("/{job_id}", response_model=ImportJobOut)
def get_import_job(job_id: str, db: Session = Depends(get_db)) -> ImportJob:
    job = db.get(ImportJob, job_id)
    if job is None:
        raise HTTPException(status_code=404, detail="Import-taak niet gevonden")
    return job
