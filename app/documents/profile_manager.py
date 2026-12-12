"""
Candidate master profile and CV repository management.
Ensures no qualification fabrication and preserves original CVs immutably.
"""
import re
import shutil
import json
from pathlib import Path
from typing import Dict, Any, Optional, List
from sqlalchemy.orm import Session

from app.config import settings
from app.database.models import Candidate, Resume, Skill, utcnow
from app.database.repositories import CandidateRepository, ResumeRepository
from app.documents.cv_parser import CVParser
from app.core.logging_config import logger

class ProfileManager:
    @staticmethod
    def upload_cv(db: Session, file_path: Path, candidate_id: Optional[int] = None, version_name: str = "Default") -> Resume:
        """
        Store CV immutably into data/cvs/, compute SHA-256, parse text, and link to candidate.
        """
        if not file_path.exists():
            raise FileNotFoundError(f"File not found: {file_path}")

        file_hash = CVParser.compute_file_hash(file_path)
        existing_resume = ResumeRepository.get_by_hash(db, file_hash)
        if existing_resume:
            logger.info("CV with hash %s already exists as Resume ID %d", file_hash, existing_resume.id)
            return existing_resume

        # Extract text using PyMuPDF or python-docx
        raw_text = CVParser.extract_text(file_path)
        parsed_data = CVParser.parse_cv_sections(raw_text)

        # Ensure candidate exists or create initial candidate from parsed data
        if candidate_id:
            candidate = CandidateRepository.get_by_id(db, candidate_id)
            if not candidate:
                raise ValueError(f"Candidate {candidate_id} not found")
        else:
            # Look up by extracted email or create new
            email = parsed_data.get("email") or "candidate@local.invalid"
            candidate = CandidateRepository.get_by_email(db, email)
            titles = [parsed_data["title"]] if parsed_data.get("title") else []
            locations = [parsed_data["location"]] if parsed_data.get("location") else []
            if not candidate:
                candidate = Candidate(
                    name=parsed_data.get("name") or "Primary Candidate",
                    email=email,
                    phone=parsed_data.get("phone") or "",
                    location=parsed_data.get("location"),
                    preferred_titles=json.dumps(titles),
                    preferred_industries=json.dumps([]),
                    preferred_locations=json.dumps(locations),
                    raw_profile_data=json.dumps(parsed_data)
                )
                db.add(candidate)
                db.commit()
                db.refresh(candidate)
            else:
                # Update existing candidate with extracted factual fields
                if parsed_data.get("name") and candidate.name in ["Primary Candidate", "Jane Doe", ""]:
                    candidate.name = parsed_data["name"]
                if parsed_data.get("phone") and not candidate.phone:
                    candidate.phone = parsed_data["phone"]
                if parsed_data.get("location") and not candidate.location:
                    candidate.location = parsed_data["location"]
                if titles and (not candidate.preferred_titles or candidate.preferred_titles == "[]"):
                    candidate.preferred_titles = json.dumps(titles)
                candidate.updated_at = utcnow()
                db.commit()
                db.refresh(candidate)

        # Securely copy CV to permanent storage
        dest_filename = f"{candidate.id}_{file_hash[:12]}_{file_path.name}"
        dest_path = settings.CV_STORAGE_DIR / dest_filename
        shutil.copy2(file_path, dest_path)

        # Create resume record
        resume = Resume(
            candidate_id=candidate.id,
            version_name=version_name,
            file_name=file_path.name,
            file_path=str(dest_path),
            file_hash=file_hash,
            file_type=file_path.suffix.lower().replace(".", ""),
            raw_text=raw_text,
            parsed_data=json.dumps(parsed_data),
            is_primary=True
        )
        db.add(resume)

        # Sync detected skills into candidate skills table
        for skill_name in parsed_data.get("skills", []):
            existing_skill = db.query(Skill).filter(
                Skill.candidate_id == candidate.id,
                Skill.skill_name == skill_name
            ).first()
            if not existing_skill:
                db.add(Skill(
                    candidate_id=candidate.id,
                    skill_name=skill_name,
                    proficiency="verified_from_cv"
                ))

        db.commit()
        db.refresh(resume)
        logger.info("Successfully ingested CV '%s' for Candidate ID %d", file_path.name, candidate.id)
        return resume

    @staticmethod
    def get_candidate_master_profile(db: Session, candidate_id: int) -> Dict[str, Any]:
        """Compile candidate profile, skills, and CV details into a consolidated dictionary."""
        candidate = CandidateRepository.get_by_id(db, candidate_id)
        if not candidate:
            raise ValueError(f"Candidate {candidate_id} not found")

        skills = [s.skill_name for s in candidate.skills]
        resumes = [
            {"id": r.id, "version": r.version_name, "file_name": r.file_name, "is_primary": r.is_primary}
            for r in candidate.resumes
        ]
        primary_resume = next((r for r in candidate.resumes if r.is_primary), None) or (
            candidate.resumes[0] if candidate.resumes else None
        )
        raw_cv_text = (primary_resume.raw_text if primary_resume and primary_resume.raw_text else "") or ""

        raw_profile = {}
        if candidate.raw_profile_data:
            try:
                raw_profile = json.loads(candidate.raw_profile_data)
            except Exception:
                raw_profile = {}

        # Derive total_experience_years factually from raw_profile or CV text (never invent 3.0)
        total_exp = raw_profile.get("total_experience_years")
        if total_exp is None and raw_cv_text:
            m = re.search(
                r"(\d{1,2})\+?\s*years?(?:\s+of)?\s+(?:progressive\s+)?(?:experience|building|working|in\b)",
                raw_cv_text,
                re.IGNORECASE,
            )
            if m:
                total_exp = float(m.group(1))

        return {
            "id": candidate.id,
            "name": candidate.name,
            "email": candidate.email,
            "phone": candidate.phone,
            "location": candidate.location,
            "notice_period": candidate.notice_period,
            "salary_expectations": candidate.salary_expectations,
            "work_authorization": candidate.work_authorization,
            "work_preference": candidate.work_preference,
            "preferred_titles": json.loads(candidate.preferred_titles or "[]"),
            "preferred_industries": json.loads(candidate.preferred_industries or "[]"),
            "preferred_locations": json.loads(candidate.preferred_locations or "[]"),
            "skills": skills,
            "education": raw_profile.get("education", []),
            "certifications": raw_profile.get("certifications", []),
            "total_experience_years": total_exp,
            "summary": raw_cv_text[:800],
            "resumes": resumes,
            "created_at": candidate.created_at,
            "updated_at": candidate.updated_at
        }
