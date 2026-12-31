import { ApiError, type OutreachClient } from '../client';
import type { NoteDraft } from '../types';
import { createHttpClient } from './client';
import { createTransport } from './transport';

/**
 * Note writes end to end through the real transport, with a fake fetch: the path, the body, the
 * `Idempotency-Key` header, and how each of the API's answers reaches the page. Nothing here reaches a server.
 */

type Call = { url: string; init: RequestInit };

function fake(...answers: Response[]) {
  const calls: Call[] = [];
  const fetchFn = vi.fn(async (url: string, init: RequestInit) => {
    calls.push({ url, init });
    return answers.shift() ?? new Response('{}', { status: 200 });
  });
  const client = createHttpClient(createTransport({ fetchFn })) as unknown as OutreachClient;
  return { client, calls };
}

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { 'Content-Type': 'application/json' } });
const envelope = (code: string, message: string, status: number) => json({ code, message, checks: [] }, status);
const headersOf = (init: RequestInit) => Object.fromEntries(Object.entries((init.headers ?? {}) as Record<string, string>).map(([k, v]) => [k.toLowerCase(), v]));
const bodyOf = (init: RequestInit) => JSON.parse(String(init.body)) as unknown;
const caught = async (p: Promise<unknown>): Promise<ApiError> => {
  try {
    await p;
  } catch (e) {
    expect(e).toBeInstanceOf(ApiError);
    return e as ApiError;
  }
  throw new Error('expected the call to fail');
};

const o = { requestId: 'req-plan-0001' };

const NOTE = { noteId: 7, revision: 4, reasonState: 'written' } as unknown as NoteDraft;

/** Each note write: how to call it, where it goes and with what body, and what it answers. */
const WRITES: {
  name: string;
  call: (c: OutreachClient) => Promise<unknown>;
  method: string;
  url: string;
  body: unknown;
  answer: unknown;
}[] = [
  {
    name: 'saveNote',
    call: (c) => c.saveNote(7, { text: 'Hi Lena.', reasonLine: 'your post on retries', revision: 3 }, o),
    method: 'PUT', url: '/api/notes/7', body: { text: 'Hi Lena.', reasonLine: 'your post on retries', revision: 3 }, answer: NOTE,
  },
  { name: 'confirmReason', call: (c) => c.confirmReason(7, 3, o), method: 'POST', url: '/api/notes/7/confirm', body: { revision: 3 }, answer: NOTE },
];

describe('notes through the transport', () => {
  for (const w of WRITES) {
    describe(w.name, () => {
      it('sends the body with the revision, keyed by the request id, and answers with what the API sent', async () => {
        const { client, calls } = fake(json(w.answer));
        expect(await w.call(client)).toEqual(w.answer);
        const call = calls[0];
        if (!call) throw new Error('no call');
        expect(call.url).toBe(w.url);
        expect(call.init.method).toBe(w.method);
        expect(bodyOf(call.init)).toEqual(w.body);
        expect(headersOf(call.init)).toMatchObject({ 'content-type': 'application/json', 'idempotency-key': o.requestId });
      });

      it('a stale revision is the API conflict, with its message kept', async () => {
        const message = 'The note changed since you loaded it. Nothing was saved.';
        const { client } = fake(envelope('conflict', message, 409));
        const err = await caught(w.call(client));
        expect(err.code).toBe('conflict');
        expect(err.message).toBe(message);
      });

      it('a retry of the same press is the same change: same key and body, and the replayed answer comes back', async () => {
        const { client, calls } = fake(json(w.answer), json(w.answer));
        const first = await w.call(client);
        const again = await w.call(client);
        expect(again).toEqual(first);
        expect(calls).toHaveLength(2);
        expect(headersOf(calls[1]!.init)['idempotency-key']).toBe(headersOf(calls[0]!.init)['idempotency-key']);
        expect(calls[1]!.init.body).toBe(calls[0]!.init.body);
      });

      it('not_allowed keeps its code and the API message', async () => {
        const message = 'The note is locked. Nothing was saved.';
        const { client } = fake(envelope('not_allowed', message, 409));
        const err = await caught(w.call(client));
        expect(err.code).toBe('not_allowed');
        expect(err.message).toBe(message);
      });

      it('bad_request reads as not_allowed with the API message', async () => {
        const message = 'A note needs some text.';
        const { client } = fake(envelope('bad_request', message, 400));
        const err = await caught(w.call(client));
        expect(err.code).toBe('not_allowed');
        expect(err.message).toBe(message);
      });

      it('an unknown note is not_found', async () => {
        const { client } = fake(envelope('not_found', 'There is no note 31.', 404));
        expect((await caught(w.call(client))).code).toBe('not_found');
      });
    });
  }

  it('a write that goes out as the tab closes is sent with keepalive', async () => {
    const { client, calls } = fake(json(NOTE));
    await client.confirmReason(31, 2, { requestId: 'req-close', keepalive: true });
    expect(calls[0]?.init.keepalive).toBe(true);
  });
});
