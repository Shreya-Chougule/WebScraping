export function friendlyAssistantError(error) {
  const detail = String(error?.message || error || '');
  const status = Number(error?.status || error?.statusCode || 0);
  if (status === 429 || /\b429\b|rate.?limit|quota/i.test(detail)) {
    return 'The assistant is busy right now. Please wait a moment and try again.';
  }
  if ([401, 403].includes(status) || /\b401\b|\b403\b|unauthori[sz]ed|forbidden/i.test(detail)) {
    return 'Your access could not be verified. Please sign in again or contact your administrator.';
  }
  return 'I couldn’t get a response just now. Please try again in a moment.';
}

export function friendlyConversationError(error, kind = 'history') {
  const detail = String(error?.message || error || '');
  const status = Number(error?.status || error?.statusCode || 0);
  if ([401, 403].includes(status) || /\b401\b|\b403\b|unauthori[sz]ed|forbidden/i.test(detail)) {
    return 'Your sign-in needs refreshing. Please sign in again to view your saved conversations.';
  }
  return kind === 'detail'
    ? 'I couldn’t open that conversation. Please try again or choose another chat.'
    : 'I couldn’t load your saved conversations. Please try again.';
}
