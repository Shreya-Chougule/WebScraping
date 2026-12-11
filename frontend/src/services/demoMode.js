export function isLocalDemoMode(nodeEnvironment, configuredFlag) {
  return nodeEnvironment !== 'production' && configuredFlag === 'true';
}

export function isLoopbackApiUrl(baseUrl) {
  try {
    const url = new URL(baseUrl);
    return ['localhost', '127.0.0.1', '[::1]'].includes(url.hostname.toLowerCase()) &&
      ['http:', 'https:'].includes(url.protocol);
  } catch {
    return false;
  }
}
