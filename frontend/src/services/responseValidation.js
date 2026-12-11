export function expectArrayResponse(data, endpoint) {
  if (!Array.isArray(data)) {
    throw new Error(`Unexpected response from ${endpoint}: expected an array.`);
  }
  return data;
}

export function expectDashboardAnalytics(data, endpoint = '/analytics/dashboard') {
  const isRecord = (value) => value && typeof value === 'object' && !Array.isArray(value);
  const isCount = (value) => Number.isInteger(value) && value >= 0;
  const isCountRecord = (value) => isRecord(value) && Object.values(value).every(isCount);
  const isSourceList = (value) =>
    Array.isArray(value) &&
    value.every((source) =>
      isRecord(source) && typeof source.source_name === 'string' && isCount(source.project_count),
    );
  const validOptionalFields = [
    ['projects_today', isCount],
    ['inserted_today', isCount],
    ['duplicates_skipped', isCount],
    ['active_sources_count', isCount],
    ['projects_by_type', isCountRecord],
    ['projects_by_source', isSourceList],
    ['scraping_runs', isCountRecord],
    ['scheduler_enabled', (value) => typeof value === 'boolean'],
    ['upcoming_schedules', Array.isArray],
  ].every(([field, validate]) => data?.[field] === undefined || validate(data[field]));

  if (!isRecord(data) || !isCount(data.total_projects) || !validOptionalFields) {
    throw new Error(
      `Unexpected response from ${endpoint}: expected a non-negative total_projects and valid analytics fields.`,
    );
  }
  return data;
}

export function expectDailyOpportunitiesResponse(data, endpoint = '/analytics/daily-opportunities') {
  if (
    !data ||
    typeof data !== 'object' ||
    Array.isArray(data) ||
    !Number.isInteger(data.total_projects) ||
    data.total_projects < 0 ||
    !Array.isArray(data.projects) ||
    !data.projects.every((project) => project && typeof project === 'object' && !Array.isArray(project)) ||
    (data.title !== undefined && typeof data.title !== 'string') ||
    (data.date !== undefined && typeof data.date !== 'string') ||
    (data.timezone !== undefined && typeof data.timezone !== 'string') ||
    (data.is_historical !== undefined && typeof data.is_historical !== 'boolean')
  ) {
    throw new Error(
      `Unexpected response from ${endpoint}: expected a non-negative total_projects and a projects array.`,
    );
  }
  return data;
}

export function expectNotificationList(data, endpoint = '/notifications') {
  if (
    !data ||
    typeof data !== 'object' ||
    !Array.isArray(data.notifications) ||
    !data.notifications.every((item) => item && typeof item === 'object' && !Array.isArray(item)) ||
    !Number.isInteger(data.unread_count) ||
    data.unread_count < 0 ||
    !Number.isInteger(data.total) ||
    data.total < 0
  ) {
    throw new Error(
      `Unexpected response from ${endpoint}: expected notifications, unread_count, and total.`,
    );
  }
  return data;
}

export function expectSchedulerStatus(data) {
  if (
    !data ||
    typeof data !== 'object' ||
    Array.isArray(data) ||
    typeof data.scheduler_enabled !== 'boolean' ||
    typeof data.running !== 'boolean' ||
    typeof data.default_timezone !== 'string'
  ) {
    throw new Error(
      'Unexpected response from /schedules/status: expected scheduler_enabled, running, and default_timezone.',
    );
  }
  return data;
}
