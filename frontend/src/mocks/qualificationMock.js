/**
 * Temporary mock adapter for Commercial Qualification & Score Explanations.
 * Isolated from real API services until the backend /qualifications contract is built.
 *
 * IMPORTANT:
 * - Never confuse `projects.confidence_score` (Python keyword classifier relevance, 0..1)
 *   with commercial qualification fit score (0..100).
 * - Factors below inspect real project fields transparently without inventing
 *   company statistics, prices, certifications, or guarantees.
 */

export const MOCK_QUALIFICATION_LABEL = 'Demo / Mock Data — Pending Backend API';

export const QUALIFICATION_STATUS_OPTIONS = [
  { value: 'qualified', label: 'Qualified' },
  { value: 'needs_review', label: 'Needs Review' },
  { value: 'disqualified', label: 'Disqualified' },
];

export function evaluateMockCommercialQualification(project, override = null) {
  const hasBudget =
    project?.budget !== null &&
    project?.budget !== undefined &&
    String(project.budget).trim() !== '';

  const techs = Array.isArray(project?.required_technologies)
    ? project.required_technologies.filter(Boolean)
    : typeof project?.required_technologies === 'string' && project.required_technologies.trim()
      ? project.required_technologies.split(',').map((t) => t.trim()).filter(Boolean)
      : [];

  const descLength = typeof project?.description === 'string' ? project.description.trim().length : 0;
  const hasDeadline = Boolean(project?.deadline);
  const hasClient = Boolean(project?.client_name && String(project.client_name).trim());
  const hasContactOrUrl = Boolean(project?.contact_info || project?.original_url);
  const isDuplicate = project?.is_duplicate === true;

  const budgetScore = hasBudget ? 25 : 5;
  const techScore = techs.length >= 2 ? 25 : techs.length === 1 ? 15 : 5;
  const scopeScore = (descLength >= 80 ? 15 : descLength >= 25 ? 10 : 4) + (hasDeadline ? 10 : 0);
  const clientScore = (hasClient ? 15 : 5) + (hasContactOrUrl ? 10 : 0);

  const rawScore = Math.max(0, Math.min(100, budgetScore + techScore + scopeScore + clientScore - (isDuplicate ? 30 : 0)));

  const defaultTier = rawScore >= 75 ? 'high' : rawScore >= 50 ? 'medium' : 'low';
  const defaultStatus = isDuplicate
    ? 'disqualified'
    : rawScore >= 65
      ? 'qualified'
      : 'needs_review';

  const factors = [
    {
      key: 'budget_clarity',
      label: 'Budget Clarity (Mock Rule)',
      points: budgetScore,
      maxPoints: 25,
      explanation: hasBudget
        ? `Listing specifies budget (${project.budget}${project.currency ? ` ${project.currency}` : ''}).`
        : 'No budget specified in listing; commercial scoping required.',
    },
    {
      key: 'tech_stack_visibility',
      label: 'Technology Stack Visibility (Mock Rule)',
      points: techScore,
      maxPoints: 25,
      explanation:
        techs.length > 0
          ? `${techs.length} required technology tag(s) detected: ${techs.join(', ')}.`
          : 'No explicit technology tags extracted.',
    },
    {
      key: 'scope_and_timeline',
      label: 'Scope & Deadline Detail (Mock Rule)',
      points: scopeScore,
      maxPoints: 25,
      explanation: `${descLength >= 80 ? 'Detailed' : descLength >= 25 ? 'Brief' : 'Minimal'} description (${descLength} chars); ${hasDeadline ? 'deadline provided' : 'no deadline provided'}.`,
    },
    {
      key: 'client_signals',
      label: 'Client & Contact Signals (Mock Rule)',
      points: clientScore,
      maxPoints: 25,
      explanation: `${hasClient ? `Client: ${project.client_name}` : 'Client name missing'}; ${project?.contact_info ? 'direct contact info present' : project?.original_url ? 'source listing URL available' : 'no contact link'}.`,
    },
  ];

  if (isDuplicate) {
    factors.push({
      key: 'duplicate_penalty',
      label: 'Duplicate Penalty (Mock Rule)',
      points: -30,
      maxPoints: 0,
      explanation: 'Project is flagged as duplicate (is_duplicate = true).',
    });
  }

  return {
    projectId: project?.id,
    commercialFitScore: rawScore,
    tier: defaultTier,
    status: override?.status || defaultStatus,
    reviewerNotes: override?.reviewerNotes || '',
    disqualificationReason:
      override?.disqualificationReason ||
      (isDuplicate ? 'Marked as duplicate in backend project record.' : ''),
    factors,
    isMock: true,
  };
}
