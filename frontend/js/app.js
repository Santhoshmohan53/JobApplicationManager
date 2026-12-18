// Job Application Manager Frontend Controller
let currentAppId = null;
let currentCandidate = null;

document.addEventListener("DOMContentLoaded", () => {
  refreshDashboard();
  loadPrimaryCandidate();
});

function switchTab(tabName) {
  document.querySelectorAll("aside .nav-item").forEach(item => item.classList.remove("active"));
  document.querySelectorAll("main > section").forEach(sec => sec.style.display = "none");

  const activeLink = document.querySelector(`aside a[onclick*="${tabName}"]`);
  if (activeLink) activeLink.classList.add("active");

  const targetSec = document.getElementById(`tab-${tabName}`);
  if (targetSec) targetSec.style.display = "block";

  if (tabName === "overview") refreshDashboard();
  else if (tabName === "discovery") loadJobs();
  else if (tabName === "applications") loadApplications();
  else if (tabName === "profile") loadPrimaryCandidate();
  else if (tabName === "status") loadSystemStatus();
}

async function refreshDashboard() {
  try {
    const [countsRes, jobsRes, queueRes, dueRes, gapsRes, calRes] = await Promise.all([
      fetch("/api/applications/counts"),
      fetch("/api/jobs?limit=100"),
      fetch("/api/applications?status=QUEUED_FOR_APPROVAL&limit=10"),
      fetch("/api/applications/followups/due"),
      fetch("/api/jobs/analytics/skill-gaps"),
      fetch("/api/jobs/analytics/calibration")
    ]);

    const counts = await countsRes.json();
    const jobs = await jobsRes.json();
    const queuedApps = await queueRes.json();
    const dueFollowups = dueRes.ok ? await dueRes.json() : [];
    const gaps = gapsRes.ok ? await gapsRes.json() : { top_missing_skills: [] };
    const cal = calRes.ok ? await calRes.json() : { bands: {} };

    document.getElementById("metric-jobs-total").innerText = jobs.length;
    document.getElementById("metric-apps-queued").innerText = counts.QUEUED_FOR_APPROVAL || 0;
    document.getElementById("metric-apps-approved").innerText = counts.APPROVED || 0;
    document.getElementById("metric-apps-submitted").innerText = counts.SUBMITTED || 0;
    document.getElementById("metric-apps-verify").innerText = counts.REQUIRES_VERIFICATION || 0;
    document.getElementById("metric-apps-interviews").innerText = (counts.INTERVIEW || 0) + (counts.OFFER || 0);
    const dueEl = document.getElementById("metric-followups-due");
    if (dueEl) dueEl.innerText = dueFollowups.length;

    const analyticsEl = document.getElementById("overview-analytics-summary");
    if (analyticsEl) {
      const topGaps = (gaps.top_missing_skills || []).slice(0, 5).map(g => `${escapeHtml(g.skill)} (${g.count})`).join(", ") || "None detected yet";
      const band70 = cal.bands && cal.bands["70_to_100"];
      const highBand = (band70 && band70.total > 0) ? `${Math.round((band70.advance_rate || 0) * 100)}%` : "N/A";
      analyticsEl.innerHTML = `<strong>Top Skill Gaps:</strong> ${topGaps} &nbsp;|&nbsp; <strong>70-100 Score Advance Rate:</strong> ${highBand}`;
    }

    const followupsEl = document.getElementById("overview-followups-due");
    if (followupsEl) {
      if (!dueFollowups.length) {
        followupsEl.innerHTML = `<span style="color: var(--text-muted);">No follow-ups currently due.</span>`;
      } else {
        followupsEl.innerHTML = `<strong>Due Follow-Ups:</strong>` + dueFollowups.map(f => `
          <div style="display:flex; justify-content:space-between; align-items:center; margin-top:0.4rem;">
            <span>${escapeHtml(f.job_title)} @ ${escapeHtml(f.company)} — ${escapeHtml(f.action_required)}</span>
            <button class="btn btn-secondary" onclick="completeFollowup(${f.id})">Mark Done</button>
          </div>
        `).join("");
      }
    }

    const queueTbody = document.getElementById("overview-queue-table");
    if (!queuedApps.length) {
      queueTbody.innerHTML = '<tr><td colspan="5" style="text-align: center; color: var(--text-muted);">No pending applications</td></tr>';
    } else {
      queueTbody.innerHTML = queuedApps.map(a => `
        <tr>
          <td><strong>${escapeHtml(a.job_title)}</strong></td>
          <td>${escapeHtml(a.company)}</td>
          <td><span class="badge ${a.score >= 70 ? 'badge-success' : 'badge-warning'}">${a.score !== null ? a.score : 'N/A'}</span></td>
          <td><span class="badge badge-warning">${a.status}</span></td>
          <td>
            <button class="btn btn-primary" onclick="openAppModal('${a.id}')">Inspect & Decide</button>
          </td>
        </tr>
      `).join("");
    }
  } catch (err) {
    console.error("Dashboard refresh error:", err);
  }
}

async function loadJobs() {
  const source = document.getElementById("filter-source").value;
  const location = document.getElementById("filter-location").value;
  const minScore = document.getElementById("filter-min-score").value;

  let url = `/api/jobs?limit=50`;
  if (source) url += `&source=${encodeURIComponent(source)}`;
  if (location) url += `&location=${encodeURIComponent(location)}`;
  if (minScore) url += `&min_score=${encodeURIComponent(minScore)}`;

  const tbody = document.getElementById("jobs-table-body");
  tbody.innerHTML = '<tr><td colspan="7" style="text-align: center;">Loading jobs...</td></tr>';

  try {
    const res = await fetch(url);
    const jobs = await res.json();
    if (!jobs.length) {
      tbody.innerHTML = '<tr><td colspan="7" style="text-align: center; color: var(--text-muted);">No jobs matching criteria</td></tr>';
      return;
    }

    tbody.innerHTML = jobs.map(j => `
      <tr>
        <td><strong>${escapeHtml(j.title)}</strong></td>
        <td>${escapeHtml(j.company)}</td>
        <td>${escapeHtml(j.location || 'Not specified')}</td>
        <td><span class="badge badge-info">${escapeHtml(j.source_name)}</span></td>
        <td><span class="badge ${j.overall_score >= 70 ? 'badge-success' : 'badge-warning'}">${j.overall_score !== null ? j.overall_score : 'N/A'}</span></td>
        <td>${j.is_duplicate ? '<span class="badge badge-danger">Duplicate</span>' : '<span style="color: var(--success);">Original</span>'}</td>
        <td style="display: flex; gap: 0.4rem;">
          <button class="btn btn-secondary" onclick="openJobModal(${j.id})">Details</button>
          ${!j.is_duplicate ? `<button class="btn btn-primary" onclick="prepareApp(${j.id})">Prepare</button>` : ''}
        </td>
      </tr>
    `).join("");
  } catch (err) {
    tbody.innerHTML = `<tr><td colspan="7" style="color: var(--danger);">Failed loading jobs: ${err}</td></tr>`;
  }
}

async function loadApplications(statusFilter = "") {
  let url = "/api/applications?limit=100";
  if (statusFilter) url += `&status=${encodeURIComponent(statusFilter)}`;

  const tbody = document.getElementById("applications-table-body");
  tbody.innerHTML = '<tr><td colspan="7" style="text-align: center;">Loading applications...</td></tr>';

  try {
    const res = await fetch(url);
    const apps = await res.json();
    if (!apps.length) {
      tbody.innerHTML = '<tr><td colspan="7" style="text-align: center; color: var(--text-muted);">No applications found</td></tr>';
      return;
    }

    tbody.innerHTML = apps.map(a => {
      let badgeClass = "badge-info";
      if (a.status === "APPROVED") badgeClass = "badge-success";
      else if (a.status === "QUEUED_FOR_APPROVAL" || a.status === "REQUIRES_MANUAL_APPLY") badgeClass = "badge-warning";
      else if (a.status === "REQUIRES_VERIFICATION" || a.status === "REQUIRES_LOGIN" || a.status === "REJECTED") badgeClass = "badge-danger";

      return `
        <tr>
          <td><code>${a.id.substring(0, 8)}</code></td>
          <td><strong>${escapeHtml(a.job_title)}</strong></td>
          <td>${escapeHtml(a.company)}</td>
          <td><span class="badge ${badgeClass}">${a.status}</span></td>
          <td>${a.score !== null ? a.score : 'N/A'}</td>
          <td>${a.submission_method}</td>
          <td style="display: flex; gap: 0.4rem; flex-wrap: wrap;">
            <button class="btn btn-secondary" onclick="openAppModal('${a.id}')">Inspect</button>
            ${a.job_url ? `<a class="btn btn-secondary" href="${escapeHtml(a.job_url)}" target="_blank" rel="noopener">Open &amp; Co-pilot</a>` : ''}
            ${(a.status === "APPROVED" || a.status === "REQUIRES_LOGIN") ? `<button class="btn btn-success" onclick="submitApp('${a.id}')">Auto-Submit</button>` : ''}
            ${(a.status === "REQUIRES_MANUAL_APPLY" || a.status === "REQUIRES_VERIFICATION" || a.status === "APPROVED") ? `<button class="btn btn-primary" onclick="markCopilotApplied('${a.id}')">Mark Applied</button>` : ''}
          </td>
        </tr>
      `;
    }).join("");
  } catch (err) {
    tbody.innerHTML = `<tr><td colspan="7" style="color: var(--danger);">Failed loading applications: ${err}</td></tr>`;
  }
}

async function markCopilotApplied(appId) {
  try {
    const res = await fetch(`/api/applications/${appId}/mark-applied`, { method: "POST" });
    const data = await res.json();
    if (res.ok) {
      loadApplications();
      loadOverview();
    } else {
      alert(`Error: ${data.detail || "Could not mark applied"}`);
    }
  } catch (err) {
    alert(`Request error: ${err}`);
  }
}

function filterApps(status) {
  loadApplications(status);
}

async function prepareApp(jobId) {
  if (!currentCandidate) {
    alert("Please upload a CV or create a candidate profile first.");
    return;
  }
  try {
    const res = await fetch(`/api/applications/prepare?job_id=${jobId}&candidate_id=${currentCandidate.id}`, { method: "POST" });
    const data = await res.json();
    if (res.ok) {
      alert(`Application prepared and placed in Approval Queue (ID: ${data.application_id})`);
      switchTab("applications");
    } else {
      alert(`Error: ${data.detail || "Could not prepare application"}`);
    }
  } catch (err) {
    alert(`Request error: ${err}`);
  }
}

async function openJobModal(jobId) {
  try {
    const res = await fetch(`/api/jobs/${jobId}`);
    const j = await res.json();
    document.getElementById("modal-job-title").innerText = j.title;
    document.getElementById("modal-job-company").innerText = `${j.company} · ${j.location || 'Location Not Specified'} · Platform: ${j.source}`;
    
    const scoreBox = document.getElementById("modal-job-score-box");
    const hostBadge = `<span class="badge ${j.host_classification === 'unverified' ? 'badge-warning' : 'badge-info'}">Host: ${escapeHtml(j.host_classification || 'unknown')}</span>`;
    const guardBadge = j.security_verdict === 'warning'
      ? `<span class="badge badge-danger">PostingGuard Warning</span>`
      : `<span class="badge badge-success">PostingGuard Clean</span>`;
    const repostBadge = (j.repost_info && j.repost_info.is_repost)
      ? `<span class="badge badge-danger">Repost (${j.repost_info.repost_count}x)</span>`
      : "";
    const badgesRow = `<div style="margin-bottom: 0.4rem; display: flex; flex-wrap: wrap; gap: 0.4rem;">${hostBadge} ${guardBadge} ${repostBadge}</div>`;
    if (j.score) {
      scoreBox.innerHTML = `
        ${badgesRow}
        <strong>Match Score: ${j.score.overall_score}/100</strong> (Eligible: ${j.score.is_eligible ? 'Yes' : 'No'})<br>
        <span style="font-size: 0.8rem; color: var(--text-muted);">${escapeHtml(j.score.explanation || '')}</span>
      `;
    } else {
      scoreBox.innerHTML = `${badgesRow}<em>Match score pending calculation.</em>`;
    }

    const liveBtn = document.getElementById("btn-modal-liveness");
    if (liveBtn) {
      liveBtn.onclick = async () => {
        try {
          const lres = await fetch(`/api/jobs/${j.id}/liveness`);
          const ldata = await lres.json();
          if (!lres.ok) {
            alert(`Liveness check error: ${ldata.detail || 'Unknown error'}`);
            return;
          }
          alert(`Liveness: ${ldata.liveness.status.toUpperCase()} (${ldata.liveness.reason})`);
        } catch (err) {
          alert(`Liveness request failed: ${err}`);
        }
      };
    }

    document.getElementById("modal-job-desc").innerText = j.description_raw;
    const prepBtn = document.getElementById("btn-modal-prepare");
    prepBtn.onclick = () => { closeModal('job-modal'); prepareApp(j.id); };
    if (j.is_duplicate) prepBtn.style.display = "none";
    else prepBtn.style.display = "inline-flex";

    document.getElementById("job-modal").style.display = "flex";
  } catch (err) {
    alert(`Could not load job details: ${err}`);
  }
}

async function openAppModal(appId) {
  currentAppId = appId;
  try {
    const res = await fetch(`/api/applications/${appId}`);
    const app = await res.json();
    document.getElementById("modal-app-title").innerText = `Application Review: ${app.job ? app.job.title : 'Job'}`;
    
    let answersHtml = app.answers.map(ans => `
      <div style="margin-top: 0.8rem; padding: 0.8rem; background: var(--bg-secondary); border-radius: 4px;">
        <strong>Q: ${escapeHtml(ans.question)}</strong>
        <p style="margin-top: 0.4rem; font-size: 0.85rem; color: #cbd5e1;">A: ${escapeHtml(ans.final || ans.drafted)}</p>
      </div>
    `).join("");

    let historyHtml = app.events.map(ev => `
      <li style="font-size: 0.8rem; color: var(--text-muted);">
        [${ev.time ? ev.time.substring(0, 16) : ''}] <strong>${ev.event_type}</strong>: ${ev.details || ''}
      </li>
    `).join("");

    const docs = app.generated_docs || {};
    const docLinks = [];
    if (docs.cover_letter_docx) docLinks.push(`<a class="btn btn-secondary" href="/api/applications/${app.id}/documents/cover_letter_docx" target="_blank">Cover Letter (.docx)</a>`);
    if (docs.cv_pdf) docLinks.push(`<a class="btn btn-secondary" href="/api/applications/${app.id}/documents/cv_pdf" target="_blank">Tailored CV (.pdf)</a>`);

    document.getElementById("modal-app-details").innerHTML = `
      <p><strong>Company:</strong> ${app.job ? escapeHtml(app.job.company) : ''}</p>
      <p><strong>Status:</strong> <span class="badge badge-warning">${app.status}</span></p>
      <p><strong>Notes:</strong> ${escapeHtml(app.notes || 'None')}</p>
      ${docLinks.length ? `<div style="margin-top:0.6rem; display:flex; gap:0.5rem;">${docLinks.join("")}</div>` : ''}
      <h4 style="margin-top: 1rem;">Drafted Questionnaire Answers:</h4>
      ${answersHtml || '<p style="color: var(--text-muted);">None</p>'}
      <h4 style="margin-top: 1.2rem;">Application Event History:</h4>
      <ul style="margin-top: 0.5rem; padding-left: 1.2rem;">${historyHtml}</ul>
    `;
    const prepBox = document.getElementById("modal-interview-prep-box");
    if (prepBox) { prepBox.style.display = "none"; prepBox.innerHTML = ""; }

    const approveBtn = document.getElementById("btn-modal-approve");
    const rejectBtn = document.getElementById("btn-modal-reject");
    if (app.status === "QUEUED_FOR_APPROVAL") {
      approveBtn.style.display = "inline-flex";
      rejectBtn.style.display = "inline-flex";
    } else {
      approveBtn.style.display = "none";
      rejectBtn.style.display = "none";
    }

    document.getElementById("app-modal").style.display = "flex";
  } catch (err) {
    alert(`Could not load application details: ${err}`);
  }
}

async function approveCurrentApp() {
  if (!currentAppId) return;
  const comments = prompt("Optional approval comments / instructions:", "Approved for submission");
  if (comments === null) return;
  try {
    const res = await fetch(`/api/applications/${currentAppId}/approve?comments=${encodeURIComponent(comments)}`, { method: "POST" });
    if (res.ok) {
      alert("Application approved successfully!");
      closeModal('app-modal');
      refreshDashboard();
      loadApplications();
    } else {
      const err = await res.json();
      alert(`Approval error: ${err.detail}`);
    }
  } catch (e) {
    alert(`Error: ${e}`);
  }
}

async function rejectCurrentApp() {
  if (!currentAppId) return;
  const comments = prompt("Reason for rejection:", "Does not match current goals");
  if (comments === null) return;
  try {
    const res = await fetch(`/api/applications/${currentAppId}/reject?comments=${encodeURIComponent(comments)}`, { method: "POST" });
    if (res.ok) {
      alert("Application rejected.");
      closeModal('app-modal');
      refreshDashboard();
      loadApplications();
    } else {
      const err = await res.json();
      alert(`Rejection error: ${err.detail}`);
    }
  } catch (e) {
    alert(`Error: ${e}`);
  }
}

async function submitApp(appId) {
  if (!confirm("Execute automated browser submission for this approved application?")) return;
  try {
    const res = await fetch(`/api/applications/${appId}/submit?method=AUTOMATED`, { method: "POST" });
    const data = await res.json();
    if (res.ok) {
      alert(`Submission completed! Status: ${data.new_status}\nDetails: ${data.result}`);
      loadApplications();
      refreshDashboard();
    } else {
      alert(`Submission error: ${data.detail}`);
    }
  } catch (e) {
    alert(`Error: ${e}`);
  }
}

async function updateCandidateSelector(selectedId) {
  try {
    const res = await fetch("/api/candidates");
    const candidates = await res.json();
    const selector = document.getElementById("candidate-selector");
    if (!selector) return;

    if (!candidates.length) {
      selector.innerHTML = '<option value="">No Candidates</option>';
      return;
    }

    selector.innerHTML = candidates.map(c => `
      <option value="${c.id}" ${c.id === selectedId ? 'selected' : ''}>
        ${escapeHtml(c.name)} (${c.resumes_count} CV${c.resumes_count === 1 ? '' : 's'})
      </option>
    `).join("");
  } catch (err) {
    console.error("Error updating candidate selector:", err);
  }
}

function onCandidateSelectChanged(candidateId) {
  if (candidateId) {
    localStorage.setItem("active_candidate_id", candidateId);
    loadPrimaryCandidate(candidateId);
  }
}

async function loadPrimaryCandidate(candidateId = null) {
  try {
    if (!candidateId) {
      candidateId = localStorage.getItem("active_candidate_id");
    }

    const endpoint = candidateId ? `/api/candidates/${candidateId}` : "/api/candidates/primary";
    const res = await fetch(endpoint);
    const data = await res.json();
    const container = document.getElementById("candidate-details-container");
    const list = document.getElementById("cv-versions-list");

    if (!data || !data.id) {
      container.innerHTML = `<p style="color: var(--text-muted);">No candidate profile active. Upload a CV to initialize profile automatically.</p>`;
      if (list) list.innerHTML = `<li style="color: var(--text-muted);">No CVs uploaded yet</li>`;
      return;
    }

    currentCandidate = data;
    localStorage.setItem("active_candidate_id", data.id);
    await updateCandidateSelector(data.id);

    container.innerHTML = `
      <p><strong>Name:</strong> ${escapeHtml(data.name)}</p>
      <p><strong>Email:</strong> ${escapeHtml(data.email)}</p>
      <p><strong>Phone:</strong> ${escapeHtml(data.phone || 'N/A')}</p>
      <p><strong>Location:</strong> ${escapeHtml(data.location || 'N/A')}</p>
      <p><strong>Preferred Titles:</strong> ${escapeHtml((data.preferred_titles || []).join(", ") || 'N/A')}</p>
      <p><strong>Work Preference:</strong> ${escapeHtml(data.work_preference)}</p>
      <div style="margin-top: 1rem;">
        <strong>Skills (${data.skills.length}):</strong>
        <div style="display: flex; flex-wrap: wrap; gap: 0.4rem; margin-top: 0.5rem;">
          ${data.skills.map(s => `<span class="badge badge-info">${escapeHtml(s)}</span>`).join("")}
        </div>
      </div>
    `;

    if (list) {
      if (data.resumes && data.resumes.length) {
        list.innerHTML = data.resumes.map(r => `
          <li style="padding: 0.5rem; background: var(--bg-secondary); border-radius: 4px; font-size: 0.85rem;">
            <strong>${escapeHtml(r.version)}</strong> - ${escapeHtml(r.file_name)} ${r.is_primary ? '<span class="badge badge-success">Primary</span>' : ''}
          </li>
        `).join("");
      } else {
        list.innerHTML = `<li style="color: var(--text-muted);">No CVs uploaded yet</li>`;
      }
    }
  } catch (err) {
    console.error("Error loading candidate profile:", err);
  }
}

async function handleCvUpload(event) {
  event.preventDefault();
  const fileInput = document.getElementById("cv-file-input");
  const versionName = document.getElementById("cv-version-name").value;
  const statusDiv = document.getElementById("cv-upload-status");

  if (!fileInput.files.length) return;
  const formData = new FormData();
  formData.append("file", fileInput.files[0]);
  formData.append("version_name", versionName);
  if (currentCandidate && currentCandidate.id) {
    formData.append("candidate_id", currentCandidate.id);
  }

  statusDiv.innerHTML = '<span style="color: var(--accent);">Uploading and extracting CV...</span>';

  try {
    const res = await fetch("/api/candidates/upload_cv", {
      method: "POST",
      body: formData
    });
    const result = await res.json();
    if (res.ok) {
      statusDiv.innerHTML = `<span style="color: var(--success);">CV parsed successfully! Resume ID: ${result.resume_id}</span>`;
      localStorage.setItem("active_candidate_id", result.candidate_id);
      loadPrimaryCandidate(result.candidate_id);
    } else {
      statusDiv.innerHTML = `<span style="color: var(--danger);">Upload error: ${result.detail}</span>`;
    }
  } catch (err) {
    statusDiv.innerHTML = `<span style="color: var(--danger);">Network error: ${err}</span>`;
  }
}

async function loadSystemStatus() {
  try {
    const res = await fetch("/api/settings/status");
    const data = await res.json();
    document.getElementById("status-db-integrity").innerText = data.database.integrity.integrity_check;
    document.getElementById("status-ai-health").innerText = data.ai_provider.health.status.toUpperCase();
    document.getElementById("status-backups-count").innerText = data.backups.count;

    const eventsRes = await fetch("/api/settings/events?limit=20");
    const events = await eventsRes.json();
    const tbody = document.getElementById("system-events-body");
    if (!events.length) {
      tbody.innerHTML = '<tr><td colspan="4" style="text-align: center; color: var(--text-muted);">No system events logged</td></tr>';
      return;
    }
    tbody.innerHTML = events.map(e => `
      <tr>
        <td>${e.created_at ? e.created_at.substring(0, 19).replace('T', ' ') : ''}</td>
        <td><span class="badge ${e.severity === 'CRITICAL' || e.severity === 'ERROR' ? 'badge-danger' : 'badge-info'}">${e.severity}</span></td>
        <td><code>${escapeHtml(e.event_type)}</code></td>
        <td>${escapeHtml(e.message)}</td>
      </tr>
    `).join("");
  } catch (err) {
    console.error("Failed loading system status:", err);
  }
}

async function triggerManualBackup() {
  try {
    const res = await fetch("/api/settings/backup", { method: "POST" });
    const data = await res.json();
    if (res.ok) {
      alert(`Backup created successfully: ${data.backup_file}`);
      loadSystemStatus();
    } else {
      alert(`Backup failed: ${data.detail}`);
    }
  } catch (err) {
    alert(`Error: ${err}`);
  }
}

function exportExcel() {
  window.open("/api/applications/export/excel", "_blank");
}

async function loadCurrentAppInterviewPrep() {
  if (!currentAppId) return;
  try {
    const res = await fetch(`/api/applications/${currentAppId}/interview-prep`, { method: "POST" });
    const data = await res.json();
    if (!res.ok) {
      alert(`Interview prep error: ${data.detail}`);
      return;
    }
    const qs = (data.likely_questions || []).map(q => `<li><strong>${escapeHtml(q.question)}</strong> (${escapeHtml(q.focus)})</li>`).join("");
    const bridges = (data.gap_bridges || []).map(b => `<li><strong>${escapeHtml(b.skill)}:</strong> ${escapeHtml(b.strategy)}</li>`).join("");
    const prepBox = document.getElementById("modal-interview-prep-box");
    if (prepBox) {
      prepBox.style.display = "block";
      prepBox.innerHTML = `
        <strong>Interview Prep: ${escapeHtml(data.job_title)} @ ${escapeHtml(data.company)}</strong>
        <p style="margin-top:0.4rem;"><strong>Strengths:</strong> ${escapeHtml((data.matching_strengths || []).join(", ") || "N/A")}</p>
        ${bridges ? `<p style="margin-top:0.4rem;"><strong>Gap Bridges:</strong></p><ul style="padding-left:1.2rem;">${bridges}</ul>` : ""}
        <p style="margin-top:0.4rem;"><strong>Likely Questions:</strong></p><ul style="padding-left:1.2rem;">${qs}</ul>
        ${data.ai_coaching_notes ? `<p style="margin-top:0.4rem;"><strong>AI Coaching Notes:</strong><br>${escapeHtml(data.ai_coaching_notes)}</p>` : ""}
      `;
    }
  } catch (e) {
    alert(`Error: ${e}`);
  }
}

async function scheduleCurrentAppCadence() {
  if (!currentAppId) return;
  try {
    const res = await fetch(`/api/applications/${currentAppId}/followups/cadence`, { method: "POST" });
    const data = await res.json();
    if (res.ok) {
      const msg = data.already_scheduled
        ? `Follow-up cadence already exists (${data.scheduled_count} total reminders).`
        : `Scheduled ${data.newly_scheduled_count} follow-up reminder(s) (Day 3 / 7 / 14).`;
      alert(msg);
      refreshDashboard();
    } else {
      alert(`Cadence error: ${data.detail}`);
    }
  } catch (e) {
    alert(`Error: ${e}`);
  }
}

async function completeFollowup(followupId) {
  try {
    const res = await fetch(`/api/applications/followups/${followupId}/complete`, { method: "POST" });
    if (res.ok) refreshDashboard();
    else alert("Could not mark follow-up as completed.");
  } catch (e) {
    alert(`Error: ${e}`);
  }
}

function closeModal(id) {
  document.getElementById(id).style.display = "none";
}

function escapeHtml(str) {
  if (!str) return "";
  return String(str).replace(/[&<>"']/g, m => ({
    '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;', "'": '&#039;'
  })[m]);
}
