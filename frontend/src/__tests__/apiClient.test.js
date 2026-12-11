import { apiRequest, createApiClient, ApiError } from '../services/apiClient';

describe('apiClient', () => {
  afterEach(() => {
    jest.restoreAllMocks();
  });

  test('attaches Authorization Bearer header when token is provided', async () => {
    const fetchSpy = jest.spyOn(global, 'fetch').mockResolvedValue({
      ok: true,
      status: 200,
      json: () => Promise.resolve({ status: 'ok' }),
    });

    const client = createApiClient({ getToken: () => 'jwt-token-123' });
    const data = await client.get('/projects');

    expect(data).toEqual({ status: 'ok' });
    expect(fetchSpy).toHaveBeenCalledWith(
      expect.stringMatching(/\/projects$/),
      expect.objectContaining({
        method: 'GET',
        credentials: 'omit',
        headers: expect.objectContaining({
          Authorization: 'Bearer jwt-token-123',
        }),
      })
    );
  });

  test('triggers onUnauthorized on 401 and throws ApiError', async () => {
    jest.spyOn(global, 'fetch').mockResolvedValue({
      ok: false,
      status: 401,
      json: () => Promise.resolve({ detail: 'Authentication token has expired.' }),
    });

    const onUnauthorized = jest.fn();
    const client = createApiClient({
      getToken: () => 'expired-token',
      onUnauthorized,
    });

    await expect(client.get('/analytics/dashboard')).rejects.toMatchObject({
      name: 'ApiError',
      status: 401,
      isAuthError: true,
      message: 'Authentication token has expired.',
    });
    expect(onUnauthorized).toHaveBeenCalledTimes(1);
  });

  test('skips onUnauthorized when skipAuthErrorHandler is true', async () => {
    jest.spyOn(global, 'fetch').mockResolvedValue({
      ok: false,
      status: 401,
      json: () => Promise.resolve({ detail: 'Invalid email or password.' }),
    });

    const onUnauthorized = jest.fn();

    await expect(
      apiRequest('/auth/login', {
        method: 'POST',
        body: { email: 'a@b.com', password: 'wrong' },
        skipAuthErrorHandler: true,
        onUnauthorized,
      })
    ).rejects.toThrow('Invalid email or password.');

    expect(onUnauthorized).not.toHaveBeenCalled();
  });

  test('throws permission ApiError on 403 Forbidden without signing out', async () => {
    jest.spyOn(global, 'fetch').mockResolvedValue({
      ok: false,
      status: 403,
      json: () => Promise.resolve({ detail: 'Administrator access required.' }),
    });

    const onUnauthorized = jest.fn();
    const client = createApiClient({
      getToken: () => 'viewer-token',
      onUnauthorized,
    });

    await expect(client.del('/projects/123')).rejects.toMatchObject({
      status: 403,
      isPermissionError: true,
      isAuthError: false,
      message: 'Administrator access required.',
    });
    expect(onUnauthorized).not.toHaveBeenCalled();
  });

  test('handles 204 No Content and network errors cleanly', async () => {
    jest.spyOn(global, 'fetch').mockResolvedValueOnce({
      ok: true,
      status: 204,
    });

    const client = createApiClient({ getToken: () => 'admin-token' });
    await expect(client.del('/projects/1')).resolves.toBeNull();

    jest.spyOn(global, 'fetch').mockRejectedValueOnce(new Error('Network down'));
    await expect(client.get('/projects')).rejects.toBeInstanceOf(ApiError);
  });

  test('rejects absolute or protocol-relative URLs before sending the bearer token', async () => {
    const fetchSpy = jest.spyOn(global, 'fetch');
    const client = createApiClient({ getToken: () => 'must-not-leak' });

    await expect(client.get('https://attacker.example/collect')).rejects.toBeInstanceOf(ApiError);
    await expect(client.get('//attacker.example/collect')).rejects.toBeInstanceOf(ApiError);

    expect(fetchSpy).not.toHaveBeenCalled();
  });

  test('passes AbortSignal through to the backend request', async () => {
    const fetchSpy = jest.spyOn(global, 'fetch').mockResolvedValue({
      ok: true,
      status: 200,
      json: () => Promise.resolve({ status: 'ok' }),
    });
    const controller = new AbortController();
    const client = createApiClient();

    await client.get('/teams/my-membership', { signal: controller.signal });

    expect(fetchSpy).toHaveBeenCalledWith(
      expect.stringMatching(/\/teams\/my-membership$/),
      expect.objectContaining({ signal: controller.signal })
    );
  });

  test('serializes PUT updates through the shared authenticated client', async () => {
    const fetchSpy = jest.spyOn(global, 'fetch').mockResolvedValue({
      ok: true,
      status: 200,
      json: () => Promise.resolve({ status: 'updated' }),
    });
    const client = createApiClient({ getToken: () => 'demo-token' });
    await expect(client.put('/proposals/p1/pricing', { currency: 'USD' })).resolves.toEqual({ status: 'updated' });
    expect(fetchSpy).toHaveBeenCalledWith(expect.stringMatching(/\/proposals\/p1\/pricing$/), expect.objectContaining({
      method: 'PUT',
      headers: expect.objectContaining({ Authorization: 'Bearer demo-token', 'Content-Type': 'application/json' }),
      body: JSON.stringify({ currency: 'USD' }),
    }));
  });
});
