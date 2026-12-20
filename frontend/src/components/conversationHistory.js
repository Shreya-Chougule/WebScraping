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
