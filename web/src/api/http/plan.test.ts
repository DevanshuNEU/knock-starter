import { planMethods } from './plan';
import type { Transport } from './transport';
describe('note writes', () => {
  const o = { requestId: 'req-12345678' };

  it('a note save puts the edit and a confirm posts the revision', async () => {
    const note = { noteId: 7, reasonState: 'written' };
    const send = vi.fn(async () => note);
    const t = { get: vi.fn(), send } as unknown as Transport;
    const m = planMethods(t);
    expect(await m.saveNote!(7, { text: 'Hi Lena.', reasonLine: 'your post', revision: 2 }, o)).toBe(note);
    expect(send).toHaveBeenLastCalledWith('PUT', '/api/notes/7', { text: 'Hi Lena.', reasonLine: 'your post', revision: 2 }, o);
    await m.confirmReason!(7, 3, o);
    expect(send).toHaveBeenLastCalledWith('POST', '/api/notes/7/confirm', { revision: 3 }, o);
  });

  it('a refusal reaches the caller', async () => {
    const send = vi.fn(async () => { throw new Error('not_allowed'); });
    const t = { get: vi.fn(), send } as unknown as Transport;
    await expect(planMethods(t).confirmReason!(31, 1, o)).rejects.toThrow('not_allowed');
  });
});
