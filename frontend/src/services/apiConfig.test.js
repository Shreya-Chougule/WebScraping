const {
  readEnvValue,
  resolveDevelopmentApiBase,
  resolveDevelopmentPort,
  validateApiBaseUrl,
} = require('../../scripts/apiConfig');

test('development API target follows the root ScrapeScout API URL without exposing other env values', () => {
  expect(resolveDevelopmentApiBase({
    rootEnvContents: '\uFEFFPRIVATE_TOKEN=not-read\r\nSCRAPESCOUT_API_BASE_URL="http://127.0.0.1:8015"\r\n',
  })).toBe('http://127.0.0.1:8015');
});

test('root integration API target wins over a stale inherited React API target', () => {
  expect(resolveDevelopmentApiBase({
    existingApiBase: 'https://api.example.test',
    rootEnvContents: 'SCRAPESCOUT_API_BASE_URL=http://127.0.0.1:8015',
  })).toBe('http://127.0.0.1:8015');
});

test('explicit ScrapeScout process override takes precedence for an isolated run', () => {
  expect(resolveDevelopmentApiBase({
    explicitApiBase: 'http://127.0.0.1:8123',
    existingApiBase: 'https://stale.example.test',
    rootEnvContents: 'SCRAPESCOUT_API_BASE_URL=http://127.0.0.1:8015',
  })).toBe('http://127.0.0.1:8123');
});

test('development API target defaults to loopback only when no target is configured', () => {
  expect(resolveDevelopmentApiBase()).toBe('http://127.0.0.1:8000');
});

test('frontend development port defaults to 3012 and allows an explicit app-scoped override', () => {
  expect(resolveDevelopmentPort()).toBe('3012');
  expect(resolveDevelopmentPort('3013', '3000')).toBe('3013');
  expect(resolveDevelopmentPort('', '3014')).toBe('3014');
});

test.each(['0', '65536', '3000/api', 'secret'])('rejects invalid frontend port %s', (value) => {
  expect(() => resolveDevelopmentPort(value)).toThrow(/between 1 and 65535/);
});

test.each([
  'http://192.168.1.20:8000',
  'https://user:password@example.test',
  'https://example.test/api',
  'https://example.test/?token=secret',
])('rejects unsafe API target %s', (value) => {
  expect(() => validateApiBaseUrl(value)).toThrow();
});

test('reads only the named value from env-style configuration', () => {
  expect(readEnvValue('# ignored\nOTHER=secret\nSCRAPESCOUT_API_BASE_URL=http://localhost:8015', 'SCRAPESCOUT_API_BASE_URL'))
    .toBe('http://localhost:8015');
});
