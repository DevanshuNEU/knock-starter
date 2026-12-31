import { ApiError } from '../client';
import { postsMethods } from './posts';
import { createTransport } from './transport';
import type { Transport } from './transport';
import type { PostsView } from '../types';

const EMPTY: PostsView = { asOf: '2026-11-30T15:00:00Z', fit: [], other: [], otherCount: 0, searches: [], poll: null };
const o = { requestId: 'req-12345678' };

describe('postsMethods', () => {
  it('reads /api/posts and hands back the view as it came', async () => {
    const get = vi.fn(async () => EMPTY);
    const t = { get, send: vi.fn() } as unknown as Transport;
    expect(await postsMethods(t).posts!()).toEqual(EMPTY);
    expect(get).toHaveBeenCalledWith('/api/posts', undefined);
  });

  it('a paste posts the link, and a mark posts the status to the post', async () => {
    const send = vi.fn(async () => ({}));
    const t = { get: vi.fn(), send } as unknown as Transport;
    await postsMethods(t).clipPost!('https://x.com/maya/status/1', o);
    expect(send).toHaveBeenCalledWith('POST', '/api/posts/clip', { url: 'https://x.com/maya/status/1' }, o);
    expect(await postsMethods(t).markPost!(7, 'dm_sent', o)).toBeUndefined();
    expect(send).toHaveBeenCalledWith('POST', '/api/posts/7/mark', { status: 'dm_sent' }, o);
  });

  it('a refused paste reaches the caller as blocked, with the line to show', async () => {
    const body = { code: 'blocked', message: 'Paste a link to one post on X.', fix: '' };
    const fetchFn = vi.fn(async () => new Response(JSON.stringify(body), { status: 422 }));
    const err = await postsMethods(createTransport({ fetchFn })).clipPost!('https://example.com', o).catch((e: unknown) => e);
    expect(err).toBeInstanceOf(ApiError);
    expect(err).toMatchObject({ code: 'blocked', message: 'Paste a link to one post on X.' });
  });
});
