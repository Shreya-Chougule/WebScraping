export function friendlyAssistantError(error) {
  const detail = String(error?.message || error || '');
  const status = Number(error?.status || error?.statusCode || 0);
  if ([408, 504].includes(status) || /timed?\s*out|timeout/i.test(detail)) {
    return 'That took longer than expected. Your question may have been saved; retry the same message to continue safely.';
  }
  if (status === 429 || /\b429\b|rate.?limit|quota/i.test(detail)) {
    return 'The assistant is busy right now. Please wait a moment and try again.';
  }
  if ([401, 403].includes(status) || /\b401\b|\b403\b|unauthori[sz]ed|forbidden/i.test(detail)) {
    return 'Your access could not be verified. Please sign in again or contact your administrator.';
  }
  if (status === 503 || status === 502 || status === 500) {
    return 'The assistant could not reach an authorized data service just now. Your question may have been saved; retry the same message shortly.';
  }
  if (status === 0 || /unable to reach the backend|failed to fetch|networkerror/i.test(detail)) {
    return 'ScrapeScout could not reach the backend. Check your connection and try the same message again.';
  }
  if (status === 422) {
    return 'I couldn’t process that message as written. Please shorten it or rephrase the request.';
  }
  return 'I couldn’t get a response just now. Please try again in a moment.';
}

export function friendlyConversationError(error, kind = 'history') {
  const detail = String(error?.message || error || '');
  const status = Number(error?.status || error?.statusCode || 0);
  if ([401, 403].includes(status) || /\b401\b|\b403\b|unauthori[sz]ed|forbidden/i.test(detail)) {
    return 'Your sign-in needs refreshing. Please sign in again to view your saved conversations.';
  }
  if (kind === 'rename') return 'The conversation name could not be saved. Please try again.';
  if (kind === 'delete') return 'The conversation could not be deleted. It is still in your history.';
  return kind === 'detail'
    ? 'I couldn’t open that conversation. Please try again or choose another chat.'
    : 'I couldn’t load your saved conversations. Please try again.';
}
