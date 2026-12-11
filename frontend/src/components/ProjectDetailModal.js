import React, { useCallback, useEffect, useRef, useState } from 'react';
import { LoadingState, StatusBanner } from './FeedbackStates';

function toDateTimeLocalValue(isoString) {
  if (!isoString) return '';
  const dt = new Date(isoString);
  if (Number.isNaN(dt.getTime())) return '';
  const pad = (n) => String(n).padStart(2, '0');
  return `${dt.getFullYear()}-${pad(dt.getMonth() + 1)}-${pad(dt.getDate())}T${pad(dt.getHours())}:${pad(dt.getMinutes())}`;
}

export function parseOptionalDateTime(value, label) {
  if (!value) return { value: null, error: '' };

  const match = /^(\d{4})-(\d{2})-(\d{2})T(\d{2}):(\d{2})(?::(\d{2})(?:\.(\d{1,3}))?)?$/.exec(value);
  if (!match) return { value: null, error: `${label} must be a valid date and time.` };

  const [, year, month, day, hour, minute, second = '0'] = match;
  const daysInMonth = new Date(Number(year), Number(month), 0).getDate();
  if (
    Number(month) < 1 || Number(month) > 12 || Number(day) < 1 || Number(day) > daysInMonth ||
    Number(hour) > 23 || Number(minute) > 59 || Number(second) > 59
  ) {
    return { value: null, error: `${label} must be a valid date and time.` };
  }

  const date = new Date(value);
  if (Number.isNaN(date.getTime())) {
    return { value: null, error: `${label} must be a valid date and time.` };
  }
  return { value: date.toISOString(), error: '' };
}

function buildEditFormState(project) {
  const techs = Array.isArray(project?.required_technologies)
    ? project.required_technologies.join(', ')
    : project?.required_technologies || '';

  return {
    title: project?.title || '',
    original_url: project?.original_url || '',
    description: project?.description || '',
    source_id: project?.source_id || '',
    project_type: project?.project_type || '',
    required_technologies: techs,
    client_name: project?.client_name || '',
    location: project?.location || '',
    budget: project?.budget != null ? String(project.budget) : '',
    currency: project?.currency || '',
    posted_date: toDateTimeLocalValue(project?.posted_date),
    deadline: toDateTimeLocalValue(project?.deadline),
    contact_info: project?.contact_info || '',
    category: project?.category || '',
    confidence_score:
      project?.confidence_score !== null && project?.confidence_score !== undefined
        ? String(project.confidence_score)
        : '',
  };
}

/**
 * Modal displaying full ProjectResponse details (GET /projects/{id})
 * and editing for ProjectUpdate fields (PATCH /projects/{id}).
 */
export default function ProjectDetailModal({
  projectId,
  initialProject,
  sources,
  sourceNameById,
  api,
  canEdit = false,
  formatField,
  formatTimestamp,
  onClose,
  onProjectUpdated,
}) {
  const [project, setProject] = useState(initialProject || null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState('');
  const [success, setSuccess] = useState('');
  const [isEditing, setIsEditing] = useState(false);
  const [saving, setSaving] = useState(false);
  const savingRef = useRef(false);
  const [formState, setFormState] = useState(() => buildEditFormState(initialProject));
  const dialogRef = useRef(null);
  const closeButtonRef = useRef(null);
  const closeHandlerRef = useRef(onClose);
  closeHandlerRef.current = onClose;

  const loadProjectDetail = useCallback(async () => {
    if (!projectId) return;
    setLoading(true);
    setError('');
    try {
      const data = await api.get(`/projects/${projectId}`);
      if (data) {
        setProject(data);
        setFormState(buildEditFormState(data));
      }
    } catch (err) {
      console.error('Error loading project details:', err);
      setError(err.message || 'Unable to load project details.');
    } finally {
      setLoading(false);
    }
  }, [api, projectId]);

  useEffect(() => {
    loadProjectDetail();
  }, [loadProjectDetail]);

  useEffect(() => {
    const previouslyFocused = document.activeElement;
    const backdrop = dialogRef.current?.closest('.modal-backdrop');
    const backgroundElements = backdrop?.parentElement
      ? Array.from(backdrop.parentElement.children).filter((element) => element !== backdrop)
      : [];
    const previousInertStates = backgroundElements.map((element) => element.inert);
    backgroundElements.forEach((element) => { element.inert = true; });
    closeButtonRef.current?.focus();
    let restoringFocus = false;

    const getFocusableElements = () => Array.from(dialogRef.current?.querySelectorAll(
      'a[href], button:not([disabled]), input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])'
    ) || []).filter((element) => {
      const style = window.getComputedStyle(element);
      return element.tabIndex >= 0 && style.display !== 'none' && style.visibility !== 'hidden';
    });

    const handleDialogKeyDown = (event) => {
      if (event.key === 'Escape') {
        event.preventDefault();
        if (!savingRef.current) closeHandlerRef.current?.();
        return;
      }
      if (event.key !== 'Tab' || !dialogRef.current) return;
      const focusable = getFocusableElements();
      if (!focusable.length) {
        event.preventDefault();
        dialogRef.current.focus();
        return;
      }
      const first = focusable[0];
      const last = focusable[focusable.length - 1];
      if (!dialogRef.current.contains(document.activeElement)) {
        event.preventDefault();
        first.focus();
        return;
      }
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    };

    const handleFocusIn = (event) => {
      if (!dialogRef.current?.contains(event.target) && !restoringFocus) {
        restoringFocus = true;
        const fallback = closeButtonRef.current?.disabled
          ? getFocusableElements()[0]
          : closeButtonRef.current;
        (fallback || dialogRef.current)?.focus();
        restoringFocus = false;
      }
    };

    document.addEventListener('keydown', handleDialogKeyDown);
    document.addEventListener('focusin', handleFocusIn);
    return () => {
      document.removeEventListener('keydown', handleDialogKeyDown);
      document.removeEventListener('focusin', handleFocusIn);
      backgroundElements.forEach((element, index) => { element.inert = previousInertStates[index]; });
      if (previouslyFocused?.isConnected) previouslyFocused.focus();
    };
  }, [projectId]);

  if (!projectId) {
    return null;
  }

  const handleFieldChange = (field) => (event) => {
    const value = event.target.value;
    setFormState((prev) => ({ ...prev, [field]: value }));
  };

  const handleSave = async (event) => {
    event.preventDefault();
    if (savingRef.current) return;

    const postedDate = parseOptionalDateTime(formState.posted_date, 'Posted date');
    const deadline = parseOptionalDateTime(formState.deadline, 'Deadline');
    if (postedDate.error || deadline.error) {
      setError(postedDate.error || deadline.error);
      setSuccess('');
      return;
    }

    const parsedConfidence = formState.confidence_score.trim();
    const confidence = parsedConfidence === '' ? null : Number(parsedConfidence);
    if (confidence !== null && (!Number.isFinite(confidence) || confidence < 0 || confidence > 1)) {
      setError('Confidence score must be a number between 0 and 1.');
      setSuccess('');
      return;
    }

    if (!formState.title.trim() || !formState.original_url.trim()) {
      setError('Title and original URL are required.');
      setSuccess('');
      return;
    }

    savingRef.current = true;
    setSaving(true);
    setError('');
    setSuccess('');

    const techList = formState.required_technologies
      .split(',')
      .map((item) => item.trim())
      .filter(Boolean);

    const payload = {
      title: formState.title.trim(),
      original_url: formState.original_url.trim(),
      description: formState.description.trim() || null,
      source_id: formState.source_id || null,
      project_type: formState.project_type.trim() || null,
      required_technologies: techList,
      client_name: formState.client_name.trim() || null,
      location: formState.location.trim() || null,
      budget: formState.budget.trim() || null,
      currency: formState.currency.trim() || null,
      posted_date: postedDate.value,
      deadline: deadline.value,
      contact_info: formState.contact_info.trim() || null,
      category: formState.category.trim() || null,
      confidence_score: confidence,
    };

    try {
      const updated = await api.patch(`/projects/${projectId}`, payload);
      setProject(updated);
      setFormState(buildEditFormState(updated));
      setIsEditing(false);
      setSuccess('Project details updated.');
      if (typeof onProjectUpdated === 'function') {
        await onProjectUpdated(updated);
      }
    } catch (err) {
      console.error('Error updating project:', err);
      setError(err.message || 'Unable to update project.');
    } finally {
      savingRef.current = false;
      setSaving(false);
    }
  };

  const handleCancelEdit = () => {
    setFormState(buildEditFormState(project));
    setIsEditing(false);
    setError('');
  };

  return (
    <div
      className="modal-backdrop"
      role="presentation"
    >
      <div className="modal-card" ref={dialogRef} role="dialog" aria-modal="true" aria-labelledby="project-dialog-title" tabIndex={-1}>
        <div className="panel-header" style={{ marginBottom: 0 }}>
          <div>
            <h3 className="panel-title" id="project-dialog-title">
              <span className="visually-hidden">Project Details: </span>
              {project ? formatField(project.title) : 'Project Details'}
            </h3>
            <p className="muted-text" style={{ fontSize: '0.8rem', marginTop: 4 }}>
              ID: <code>{projectId}</code>
            </p>
          </div>

          <div className="schedule-card-actions">
            {project && !isEditing && canEdit && (
              <button
                type="button"
                className="secondary-btn"
                onClick={() => {
                  setFormState(buildEditFormState(project));
                  setIsEditing(true);
                  setSuccess('');
                }}
              >
                Edit Project
              </button>
            )}
              <button type="button" className="reset-btn" onClick={onClose} ref={closeButtonRef} disabled={saving}>
              Close
            </button>
          </div>
        </div>

        <StatusBanner type="error" message={error} onDismiss={() => setError('')} />
        <StatusBanner type="success" message={success} onDismiss={() => setSuccess('')} />

        {loading && !project ? (
          <LoadingState message="Loading full project details..." />
        ) : !project ? null : isEditing ? (
          <form onSubmit={handleSave}>
            <div className="filters-grid-advanced">
              <div className="form-group">
                <label htmlFor="editProjectTitle">Title *</label>
                <input
                  id="editProjectTitle"
                  type="text"
                  value={formState.title}
                  onChange={handleFieldChange('title')}
                  required
                />
              </div>

              <div className="form-group">
                <label htmlFor="editProjectUrl">Original URL *</label>
                <input
                  id="editProjectUrl"
                  type="url"
                  value={formState.original_url}
                  onChange={handleFieldChange('original_url')}
                  required
                />
              </div>

              <div className="form-group">
                <label htmlFor="editProjectType">Project Type</label>
                <input
                  id="editProjectType"
                  type="text"
                  placeholder="Web, Mobile, Both, Unspecified"
                  value={formState.project_type}
                  onChange={handleFieldChange('project_type')}
                />
              </div>

              <div className="form-group">
                <label htmlFor="editProjectCategory">Category</label>
                <input
                  id="editProjectCategory"
                  type="text"
                  value={formState.category}
                  onChange={handleFieldChange('category')}
                />
              </div>

              <div className="form-group">
                <label htmlFor="editProjectSource">Source</label>
                <select
                  id="editProjectSource"
                  value={formState.source_id}
                  onChange={handleFieldChange('source_id')}
                >
                  <option value="">None / Unassigned</option>
                  {sources.map((src) => (
                    <option key={src.id} value={src.id}>
                      {src.name}
                    </option>
                  ))}
                </select>
              </div>

              <div className="form-group">
                <label htmlFor="editProjectClient">Client Name</label>
                <input
                  id="editProjectClient"
                  type="text"
                  value={formState.client_name}
                  onChange={handleFieldChange('client_name')}
                />
              </div>

              <div className="form-group">
                <label htmlFor="editProjectLocation">Location</label>
                <input
                  id="editProjectLocation"
                  type="text"
                  value={formState.location}
                  onChange={handleFieldChange('location')}
                />
              </div>

              <div className="form-group">
                <label htmlFor="editProjectBudget">Budget</label>
                <input
                  id="editProjectBudget"
                  type="text"
                  value={formState.budget}
                  onChange={handleFieldChange('budget')}
                />
              </div>

              <div className="form-group">
                <label htmlFor="editProjectCurrency">Currency</label>
                <input
                  id="editProjectCurrency"
                  type="text"
                  value={formState.currency}
                  onChange={handleFieldChange('currency')}
                />
              </div>

              <div className="form-group">
                <label htmlFor="editProjectConfidence">Confidence Score</label>
                <input
                  id="editProjectConfidence"
                  type="number"
                  step="0.01"
                  min="0"
                  max="1"
                  value={formState.confidence_score}
                  onChange={handleFieldChange('confidence_score')}
                />
              </div>

              <div className="form-group">
                <label htmlFor="editProjectPostedDate">Posted Date</label>
                <input
                  id="editProjectPostedDate"
                  type="datetime-local"
                  value={formState.posted_date}
                  onChange={handleFieldChange('posted_date')}
                />
              </div>

              <div className="form-group">
                <label htmlFor="editProjectDeadline">Deadline</label>
                <input
                  id="editProjectDeadline"
                  type="datetime-local"
                  value={formState.deadline}
                  onChange={handleFieldChange('deadline')}
                />
              </div>
            </div>

            <div className="form-group">
              <label htmlFor="editProjectTech">Required Technologies (comma-separated)</label>
              <input
                id="editProjectTech"
                type="text"
                placeholder="React, FastAPI, PostgreSQL"
                value={formState.required_technologies}
                onChange={handleFieldChange('required_technologies')}
              />
            </div>

            <div className="form-group">
              <label htmlFor="editProjectContact">Contact Info</label>
              <input
                id="editProjectContact"
                type="text"
                value={formState.contact_info}
                onChange={handleFieldChange('contact_info')}
              />
            </div>

            <div className="form-group">
              <label htmlFor="editProjectDescription">Description</label>
              <textarea
                id="editProjectDescription"
                value={formState.description}
                onChange={handleFieldChange('description')}
              />
            </div>

            <div className="schedule-card-actions">
              <button type="submit" className="primary-btn" disabled={saving}>
                {saving ? 'Saving Changes...' : 'Save Changes'}
              </button>
              <button type="button" className="reset-btn" onClick={handleCancelEdit} disabled={saving}>
                Cancel
              </button>
            </div>
          </form>
        ) : (
          <>
            <div className="detail-item">
              <span>Description</span>
              <p style={{ lineHeight: 1.55 }}>{formatField(project.description)}</p>
            </div>

            <div className="detail-grid">
              <div className="detail-item">
                <span>Project Type</span>
                <strong>{formatField(project.project_type)}</strong>
              </div>
              <div className="detail-item">
                <span>Category</span>
                <strong>{formatField(project.category)}</strong>
              </div>
              <div className="detail-item">
                <span>Source</span>
                <strong>
                  {(project.source_id && sourceNameById[project.source_id]) ||
                    formatField(project.source_id)}
                </strong>
              </div>
              <div className="detail-item">
                <span>Required Technologies</span>
                <strong>{formatField(project.required_technologies)}</strong>
              </div>
              <div className="detail-item">
                <span>Client Name</span>
                <strong>{formatField(project.client_name)}</strong>
              </div>
              <div className="detail-item">
                <span>Location</span>
                <strong>{formatField(project.location)}</strong>
              </div>
              <div className="detail-item">
                <span>Budget & Currency</span>
                <strong>
                  {project.budget == null || project.budget === ''
                    ? 'Not specified'
                    : `${formatField(project.budget)} ${project.currency || ''}`.trim()}
                </strong>
              </div>
              <div className="detail-item">
                <span>Confidence Score</span>
                <strong>{formatField(project.confidence_score)}</strong>
              </div>
              <div className="detail-item">
                <span>Contact Info</span>
                <strong>{formatField(project.contact_info)}</strong>
              </div>
              <div className="detail-item">
                <span>Posted Date</span>
                <strong>{formatTimestamp(project.posted_date)}</strong>
              </div>
              <div className="detail-item">
                <span>Deadline</span>
                <strong>{formatTimestamp(project.deadline)}</strong>
              </div>
              <div className="detail-item">
                <span>Duplicate Status</span>
                <strong>{project.is_duplicate ? 'Yes' : 'No'}</strong>
              </div>
              <div className="detail-item">
                <span>Created At</span>
                <strong>{formatTimestamp(project.created_at)}</strong>
              </div>
              <div className="detail-item">
                <span>Original URL</span>
                {project.original_url ? (
                  <a
                    href={project.original_url}
                    target="_blank"
                    rel="noreferrer"
                    className="link-btn"
                  >
                    Open Source Listing ↗
                  </a>
                ) : (
                  <strong>Not specified</strong>
                )}
              </div>
            </div>
          </>
        )}
      </div>
    </div>
  );
}
