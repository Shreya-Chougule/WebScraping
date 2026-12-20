export function mergeConversationMessages(existing = [], incoming = []) {
  const byId = new Map();
  [...(Array.isArray(existing) ? existing : []), ...(Array.isArray(incoming) ? incoming : [])]
    .forEach((message) => {
      if (message?.id) byId.set(message.id, { ...(byId.get(message.id) || {}), ...message });
    });
  return [...byId.values()].sort((left, right) => {
    const leftTime = Date.parse(left.createdAt || left.created_at || '') || 0;
    const rightTime = Date.parse(right.createdAt || right.created_at || '') || 0;
    return leftTime - rightTime;
  });
}

/** Replace one optimistic client turn with its server-confirmed turn by ID.
 * The same text may be sent legitimately more than once, so content is never
 * used as a global deduplication key.
 */
export function reconcileConfirmedTurn(
  existing = [], optimisticMessageId, persistedUserMessageId, assistantMessage, persistedUserCreatedAt,
) {
  const messages = Array.isArray(existing) ? existing : [];
  if (!persistedUserMessageId) {
    // Older/partial responses cannot safely identify the user turn. Keep the
    // optimistic prompt until the authenticated history refresh can reconcile it.
    return mergeConversationMessages(messages, assistantMessage?.id ? [assistantMessage] : []);
  }
  const optimistic = messages.find((message) => message?.id === optimisticMessageId);
  const withoutOptimistic = messages.filter((message) => message?.id !== optimisticMessageId);
  const incoming = [];
  if (persistedUserMessageId && optimistic) {
    const persisted = messages.find(message => message?.id === persistedUserMessageId);
    incoming.push({
      ...optimistic,
      ...(persisted || {}),
      id: persistedUserMessageId,
      createdAt: persistedUserCreatedAt || persisted?.createdAt || persisted?.created_at || optimistic.createdAt,
    });
  }
  if (assistantMessage?.id) incoming.push(assistantMessage);
  return mergeConversationMessages(withoutOptimistic, incoming);
}
