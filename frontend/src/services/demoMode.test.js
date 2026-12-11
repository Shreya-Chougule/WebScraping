import { isLocalDemoMode, isLoopbackApiUrl } from './demoMode';

test('local demonstration mode requires an explicit development flag', () => {
  expect(isLocalDemoMode('development', 'true')).toBe(true);
  expect(isLocalDemoMode('development', '')).toBe(false);
  expect(isLocalDemoMode('test', 'true')).toBe(true);
});

test('production builds cannot enable synthetic demo behavior', () => {
  expect(isLocalDemoMode('production', 'true')).toBe(false);
});

test('demo API configuration accepts loopback only', () => {
  expect(isLoopbackApiUrl('http://127.0.0.1:8010')).toBe(true);
  expect(isLoopbackApiUrl('http://localhost:8010')).toBe(true);
  expect(isLoopbackApiUrl('https://api.example.test')).toBe(false);
  expect(isLoopbackApiUrl('/relative')).toBe(false);
});
