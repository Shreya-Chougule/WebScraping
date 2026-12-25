'use strict';

const LOOPBACK_HOSTS = new Set(['localhost', '127.0.0.1', '[::1]', '::1']);

function readEnvValue(contents, name) {
  const prefix = `${name}=`;
  for (const rawLine of String(contents || '').replace(/^\uFEFF/, '').split(/\r?\n/)) {
    const line = rawLine.trim();
    if (!line || line.startsWith('#')) continue;
    const separator = line.indexOf('=');
    if (separator < 0 || line.slice(0, separator).trim() !== name) continue;
    let value = line.slice(separator + 1).trim();
    if ((value.startsWith('"') && value.endsWith('"')) || (value.startsWith("'") && value.endsWith("'"))) {
      value = value.slice(1, -1);
    }
    return value.trim();
  }
  return '';
}

function validateApiBaseUrl(value, label = 'API base URL') {
  let parsed;
  try { parsed = new URL(String(value || '').trim()); } catch {
    throw new Error(`${label} must be an absolute HTTP(S) origin.`);
  }
  if (!['http:', 'https:'].includes(parsed.protocol)
      || parsed.username || parsed.password || parsed.pathname !== '/'
      || parsed.search || parsed.hash) {
    throw new Error(`${label} must be an origin without credentials, path, query, or fragment.`);
  }
  if (parsed.protocol === 'http:' && !LOOPBACK_HOSTS.has(parsed.hostname.toLowerCase())) {
    throw new Error(`${label} must use HTTPS outside loopback.`);
  }
  return parsed.origin;
}

function resolveDevelopmentApiBase({
  explicitApiBase = '',
  existingApiBase = '',
  rootEnvContents = '',
} = {}) {
  // A deliberate process-level ScrapeScout override is useful for isolated
  // local runs. Otherwise the integration workspace's root .env is the
  // source of truth. CRA may inherit a stale REACT_APP_API_BASE_URL from a
  // terminal or parent process, so it must not shadow the project setting.
  if (String(explicitApiBase).trim()) {
    return validateApiBaseUrl(explicitApiBase, 'SCRAPESCOUT_API_BASE_URL');
  }
  const configured = readEnvValue(rootEnvContents, 'SCRAPESCOUT_API_BASE_URL');
  if (configured) return validateApiBaseUrl(configured, 'SCRAPESCOUT_API_BASE_URL');
  if (String(existingApiBase).trim()) {
    return validateApiBaseUrl(existingApiBase, 'REACT_APP_API_BASE_URL');
  }
  return 'http://127.0.0.1:8000';
}

function resolveDevelopmentPort(explicitPort = '', existingPort = '') {
  const value = String(explicitPort || existingPort || '3012').trim();
  if (!/^\d{1,5}$/.test(value)) throw new Error('Frontend development port must be an integer between 1 and 65535.');
  const port = Number(value);
  if (!Number.isInteger(port) || port < 1 || port > 65535) {
    throw new Error('Frontend development port must be an integer between 1 and 65535.');
  }
  return String(port);
}

module.exports = { readEnvValue, validateApiBaseUrl, resolveDevelopmentApiBase, resolveDevelopmentPort };
