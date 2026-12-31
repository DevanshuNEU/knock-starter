import { useEffect, useLayoutEffect, useRef, useState, type Key, type MutableRefObject, type ReactNode } from 'react';
import { useVirtualizer } from '@tanstack/react-virtual';

/** Past this many rows a list renders only what is on screen (spec section 6). */
export const VIRTUAL_AFTER = 200;

/** Each list's own "scroll to this row", by the list's name: answers false when the row is not one of its rows. */
export type RowScrollers = Map<string, (key: Key) => boolean>;

/**
 * Rows of a long list inside a scroller it can share with other lists and headings. A short list renders every row. A
 * long one renders the rows on screen and a few around them, so 5,000 drafts open as fast as 50.
 */
export function VirtualRows<T>({
  name,
  items,
  keyOf,
  estimate,
  scroller,
  scrollers,
  render,
}: {
  name: string;
  items: T[];
  keyOf: (item: T) => Key;
  /** A row's height in pixels before it is measured. */
  estimate: number;
  /** The element that scrolls. Its first child holds everything it scrolls. */
  scroller: HTMLElement | null;
  scrollers?: MutableRefObject<RowScrollers>;
  render: (item: T) => ReactNode;
}) {
  const box = useRef<HTMLDivElement>(null);
  const virtual = items.length > VIRTUAL_AFTER;
  const [top, setTop] = useState(0);
  // TanStack Virtual hands back functions React Compiler cannot memoize; this component does not need it to.
  // eslint-disable-next-line react-hooks/incompatible-library
  const virtualizer = useVirtualizer({
    count: virtual ? items.length : 0,
    getScrollElement: () => scroller,
    estimateSize: () => estimate,
    overscan: 10,
    scrollMargin: top,
    getItemKey: (index) => {
      const item = items[index];
      return item === undefined ? index : keyOf(item);
    },
  });

  // Where these rows start in the scroller moves with everything above them, so it is read again when that changes size.
  useLayoutEffect(() => {
    const content = scroller?.firstElementChild;
    if (!virtual || !scroller || !content) return;
    const read = () => {
      if (box.current) setTop(Math.round(box.current.getBoundingClientRect().top - scroller.getBoundingClientRect().top + scroller.scrollTop));
    };
    read();
    const sizes = new ResizeObserver(read);
    sizes.observe(content);
    return () => sizes.disconnect();
  }, [virtual, scroller, items]);

  useEffect(() => {
    const all = scrollers?.current;
    if (!all || !virtual) return;
    all.set(name, (key) => {
      const at = items.findIndex((i) => keyOf(i) === key);
      if (at >= 0) virtualizer.scrollToIndex(at, { align: 'auto' });
      return at >= 0;
    });
    return () => void all.delete(name);
  });

  if (!virtual) return items.map(render);
  return (
    <div ref={box} role="presentation" className="relative" style={{ height: virtualizer.getTotalSize() }}>
      {virtualizer.getVirtualItems().map((v) => {
        const item = items[v.index];
        if (item === undefined) return null;
        return (
          <div
            key={v.key}
            role="presentation"
            data-index={v.index}
            ref={virtualizer.measureElement}
            style={{ position: 'absolute', top: 0, left: 0, width: '100%', transform: `translateY(${v.start - top}px)` }}
          >
            {render(item)}
          </div>
        );
      })}
    </div>
  );
}
