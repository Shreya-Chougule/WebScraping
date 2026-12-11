/**
 * Temporary mock adapter for Employee Availability & Lead Assignment visibility.
 * Isolated from real API services until /employees and /assignments backend APIs exist.
 *
 * IMPORTANT:
 * - Does not invent real employee availability, hours, salaries, or company metrics.
 * - Real team users (when signed in as Admin) come from GET /users; availability defaults
 *   to "Pending Backend API" unless toggled locally for UI preview.
 * - Viewers cannot call GET /users (403 Admin-only), so clearly labeled placeholder
 *   assignee slots are shown in demo mode instead.
 */

export const MOCK_ASSIGNMENTS_LABEL = 'Demo / Mock Data — Pending Backend API';

export const AVAILABILITY_STATUS_OPTIONS = [
  { value: 'pending_api', label: 'Pending Backend API (Unverified)', badgeClass: 'badge-neutral' },
  { value: 'sample_available', label: 'Sample: Available (Demo)', badgeClass: 'badge-success' },
  { value: 'sample_limited', label: 'Sample: Limited Capacity (Demo)', badgeClass: 'badge-warning' },
  { value: 'sample_busy', label: 'Sample: At Capacity (Demo)', badgeClass: 'badge-danger' },
];

export const PLACEHOLDER_ASSIGNEE_SLOTS = [
  {
    id: 'mock-slot-1',
    full_name: 'Sample Assignee Slot A (Demo Placeholder)',
    email: 'placeholder-a@demo.local',
    role: 'viewer',
    isPlaceholder: true,
  },
  {
    id: 'mock-slot-2',
    full_name: 'Sample Assignee Slot B (Demo Placeholder)',
    email: 'placeholder-b@demo.local',
    role: 'viewer',
    isPlaceholder: true,
  },
];

export function getAvailabilityMeta(statusValue) {
  return (
    AVAILABILITY_STATUS_OPTIONS.find((opt) => opt.value === statusValue) ||
    AVAILABILITY_STATUS_OPTIONS[0]
  );
}

export function buildTeamRoster({ isAdmin, realUsers, availabilityOverrides }) {
  const baseMembers =
    isAdmin && Array.isArray(realUsers) && realUsers.length > 0
      ? realUsers.map((u) => ({
          id: u.id,
          full_name: u.full_name || u.email,
          email: u.email,
          role: u.role || 'viewer',
          isPlaceholder: false,
        }))
      : PLACEHOLDER_ASSIGNEE_SLOTS;

  return baseMembers.map((member) => {
    const availabilityValue = availabilityOverrides?.[member.id] || 'pending_api';
    return {
      ...member,
      availabilityStatus: availabilityValue,
      availabilityMeta: getAvailabilityMeta(availabilityValue),
    };
  });
}
