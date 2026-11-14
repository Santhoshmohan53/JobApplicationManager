"""
API endpoints for Candidate profile management and CV upload/extraction.
"""
import shutil
from pathlib import Path
from typing import Optional, List, Dict, Any
from fastapi import APIRouter, Depends, HTTPException, UploadFile, File, Form
from sqlalchemy.orm import Session

from app.database.database import get_db
from app.database.models import Candidate, Resume, Skill
from app.database.repositories import CandidateRepository
from app.documents.profile_manager import ProfileManager
from app.config import settings

router = APIRouter()

@router.get("")
def list_candidates(db: Session = Depends(get_db)):
    """List all candidate profiles."""
    candidates = CandidateRepository.list_all(db)
    return [
        {"id": c.id, "name": c.name, "email": c.email, "resumes_count": len(c.resumes)}
        for c in candidates
    ]

@router.get("/primary")
def get_primary_candidate(db: Session = Depends(get_db)):
    """Retrieve primary candidate profile."""
    cand = CandidateRepository.get_primary_candidate(db)
    if not cand:
        return {"candidate": None}
    return ProfileManager.get_candidate_master_profile(db, cand.id)

@router.get("/{candidate_id}")
def get_candidate(candidate_id: int, db: Session = Depends(get_db)):
    """Retrieve candidate profile by ID."""
    try:
        return ProfileManager.get_candidate_master_profile(db, candidate_id)
    except Exception as e:
        raise HTTPException(status_code=404, detail=str(e))

@router.post("")
def create_or_update_candidate(data: dict, db: Session = Depends(get_db)):
    """Create or update candidate profile."""
    try:
        cand = CandidateRepository.create_or_update(db, data)
        return ProfileManager.get_candidate_master_profile(db, cand.id)
    except Exception as e:
        raise HTTPException(status_code=400, detail=str(e))

@router.post("/upload_cv")
async def upload_cv(
    file: UploadFile = File(...),
    candidate_id: Optional[int] = Form(None),
    version_name: str = Form("Primary CV"),
    db: Session = Depends(get_db)
):
    """Upload and extract PDF or Word CV into candidate profile."""
    temp_dir = settings.DATA_DIR / "temp"
    temp_dir.mkdir(parents=True, exist_ok=True)
    temp_file = temp_dir / file.filename

    try:
        with open(temp_file, "wb") as buffer:
            shutil.copyfileobj(file.file, buffer)

        resume = ProfileManager.upload_cv(
            db=db,
            file_path=temp_file,
            candidate_id=candidate_id,
            version_name=version_name
        )
        return {
            "status": "success",
            "resume_id": resume.id,
            "candidate_id": resume.candidate_id,
            "file_name": resume.file_name,
            "file_hash": resume.file_hash,
            "is_primary": resume.is_primary
        }
    except Exception as e:
        raise HTTPException(status_code=400, detail=f"CV upload/parse error: {str(e)}")
    finally:
        if temp_file.exists():
            try:
                temp_file.unlink()
            except Exception:
                pass
