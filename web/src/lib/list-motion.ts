/*
 * Rows that leave and arrive without jumping, for a list React renders. A small port of the "flip after a render" path
 * of the list-motion runtime in the craft design standard's references (MIT licensed), with its timings:
 *
 * - a removed row fades where it stood (180 ms) on a copy out of the flow, then the rows below close the gap (400 ms,
 *   starting two thirds into the fade), and the list's own height follows once;
 * - a row that arrives rises in (300 ms, 8 px), staggered 30 ms apart and capped at 240 ms;
 * - under reduced motion nothing moves: a removed row goes at once and an arriving one fades in 150 ms.
 *
 * `flipList(list, animate)` is called after every render of the list. The first call only records where each row is.
 * With `animate` false it records again and moves nothing, so a refetch the person did not cause never moves a row
 * (in a tool, nothing moves unless a person acted).
 */

export const EASE = 'cubic-bezier(.65,0,.25,1)';
const OUT = 'cubic-bezier(.2,0,0,1)';
const IN = 'cubic-bezier(.4,0,1,1)';
export const T = { move: 400, enter: 300, exit: 180, stagger: 30, cap: 240 } as const;

interface Place { x: number; y: number; w: number; h: number }
interface State { pos: Map<Element, Place>; h: number }

const state = new WeakMap<HTMLElement, State>();
const reduced = () => typeof matchMedia === 'function' && matchMedia('(prefers-reduced-motion: reduce)').matches;
const rows = (list: HTMLElement) => [...list.children].filter((e) => !e.hasAttribute('data-lm-ghost'));
const canAnimate = (e: Element) => typeof (e as HTMLElement).animate === 'function';

/** A copy of a removed row where it stood: out of the flow, hidden from assistive tech, not clickable. */
function ghost(list: HTMLElement, row: Element, p: Place): HTMLElement {
  const g = row.cloneNode(true) as HTMLElement;
  [g, ...g.querySelectorAll('[id]')].forEach((n) => n.removeAttribute('id'));
  g.setAttribute('data-lm-ghost', '');
  g.setAttribute('aria-hidden', 'true');
  g.inert = true;
  if (getComputedStyle(list).position === 'static') list.style.position = 'relative';
  Object.assign(g.style, { position: 'absolute', margin: '0', boxSizing: 'border-box', pointerEvents: 'none', left: `${p.x}px`, top: `${p.y}px`, width: `${p.w}px`, height: `${p.h}px` });
  list.append(g);
  return g;
}

export function flipList(list: HTMLElement | null, animate: boolean): void {
  if (!list) return;
  const box = list.getBoundingClientRect();
  const now = rows(list);
  const after = new Map<Element, Place>(now.map((e) => {
    const r = e.getBoundingClientRect();
    return [e, { x: r.left - box.left, y: r.top - box.top, w: r.width, h: r.height }];
  }));
  const before = state.get(list);
  state.set(list, { pos: after, h: box.height });
  if (!before || !animate || !canAnimate(list)) return;

  const still = reduced();
  const gone = [...before.pos].filter(([e]) => !after.has(e));
  const fresh = now.filter((e) => !before.pos.has(e));
  if (still) {
    fresh.forEach((e) => (e as HTMLElement).animate([{ opacity: 0 }, { opacity: 1 }], { duration: 150, easing: OUT, fill: 'backwards' }));
    return;
  }
  const wait = gone.length ? Math.round((T.exit * 2) / 3) : 0;
  for (const [e, p] of gone) {
    const g = ghost(list, e, p);
    const a = g.animate([{ opacity: 1, scale: '1' }, { opacity: 0, scale: '.98' }], { duration: T.exit, easing: IN, fill: 'forwards' });
    a.finished.then(() => g.remove(), () => g.remove());
  }
  let moved = false;
  for (const e of now) {
    const b = before.pos.get(e);
    const a = after.get(e)!;
    if (!b) continue;
    const dx = b.x - a.x;
    const dy = b.y - a.y;
    if (Math.abs(dx) + Math.abs(dy) < 0.5) continue;
    moved = true;
    (e as HTMLElement).animate([{ transform: `translate(${dx}px,${dy}px)` }, { transform: 'translate(0,0)' }], { duration: T.move, delay: wait, easing: EASE, fill: 'backwards' });
  }
  if (Math.abs(box.height - before.h) > 0.5) {
    list.animate([{ height: `${before.h}px` }, { height: `${box.height}px` }], { duration: T.move, delay: wait, easing: EASE, fill: 'backwards' });
  }
  const step = fresh.length > 1 ? Math.min(T.stagger, T.cap / (fresh.length - 1)) : 0;
  fresh.forEach((e, i) =>
    (e as HTMLElement).animate(
      [{ opacity: 0, translate: '0 -8px', scale: '.98' }, { opacity: 1, translate: '0 0', scale: '1' }],
      { duration: T.enter, delay: wait + (moved ? T.move / 2 : 0) + i * step, easing: OUT, fill: 'backwards' },
    ),
  );
}
