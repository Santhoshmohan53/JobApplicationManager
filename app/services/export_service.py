"""
Excel and CSV Export Service for job discovery and application history using openpyxl.
"""
from datetime import datetime, timezone
from pathlib import Path
from typing import Optional, List
import openpyxl
from openpyxl.styles import Font, PatternFill, Alignment, Border, Side
from sqlalchemy.orm import Session
from sqlalchemy import desc

from app.config import settings
from app.database.models import Application, Job, JobScore
from app.core.logging_config import logger

class ExportService:
    @staticmethod
    def export_applications_to_excel(db: Session, output_filename: Optional[str] = None) -> Path:
        """Export all application records and scores into a styled Excel workbook."""
        wb = openpyxl.Workbook()
        ws = wb.active
        ws.title = "Applications Report"

        # Headers
        headers = [
            "Application ID", "Job Title", "Company", "Source", "Location",
            "Status", "Match Score", "Applied Date", "Submission Method", "Notes"
        ]
        ws.append(headers)

        header_font = Font(name="Calibri", size=11, bold=True, color="FFFFFF")
        header_fill = PatternFill(start_color="1F497D", end_color="1F497D", fill_type="solid")

        for col_idx, _ in enumerate(headers, 1):
            cell = ws.cell(row=1, column=col_idx)
            cell.font = header_font
            cell.fill = header_fill
            cell.alignment = Alignment(horizontal="center", vertical="center")

        apps = db.query(Application).order_by(desc(Application.created_at)).all()
        for a in apps:
            score_rec = db.query(JobScore).filter(
                JobScore.job_id == a.job_id,
                JobScore.candidate_id == a.candidate_id
            ).first()
            score_val = f"{score_rec.overall_score:.1f}" if score_rec else "N/A"
            applied_str = a.applied_at.strftime("%Y-%m-%d %H:%M") if a.applied_at else "Not submitted"

            ws.append([
                a.id[:8] + "...",
                a.job.title if a.job else "Unknown",
                a.job.company if a.job else "Unknown",
                a.job.source.name if a.job and a.job.source else "Unknown",
                a.job.location if a.job else "Unknown",
                a.status,
                score_val,
                applied_str,
                a.submission_method or "MANUAL_ASSISTED",
                a.notes or ""
            ])

        # Auto-adjust column widths
        for col in ws.columns:
            max_len = max(len(str(cell.value or "")) for cell in col)
            col_letter = col[0].column_letter
            ws.column_dimensions[col_letter].width = max(max_len + 3, 12)

        timestamp = datetime.now(timezone.utc).strftime("%Y%m%d_%H%M%S")
        filename = output_filename or f"Job_Applications_Report_{timestamp}.xlsx"
        output_path = settings.DATA_DIR / filename
        wb.save(str(output_path))
        logger.info("Successfully exported %d applications to Excel: %s", len(apps), output_path)
        return output_path
