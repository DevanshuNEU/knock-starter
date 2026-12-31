import type { ReactNode } from 'react';
import { Link } from 'react-router';
import type { LucideIcon } from 'lucide-react';
import { Button } from '@/components/ui/button';

export type Area = 'reply' | 'iv' | 'draft' | 'bad' | 'calm' | 'apply';

/** One card: the area's colored rule, its tinted header band with the icon tile, then the body. */
export function Card({ area, id, icon: Icon, title, note, children }: { area: Area; id: string; icon: LucideIcon; title: string; note?: ReactNode; children: ReactNode }) {
  return (
    <section className="area" data-area={area} id={id} aria-labelledby={`${id}-title`}>
      <header className="ahead">
        <span className="tile" aria-hidden>
          <Icon size={16} />
        </span>
        <h2 id={`${id}-title`} tabIndex={-1}>{title}</h2>
        {note ? <span className="aside-note">{note}</span> : null}
      </header>
      <div className="abody">{children}</div>
    </section>
  );
}

/** One count in the strip; it jumps to its card. */
export function Stage({ area, to, n, label, sub }: { area: Area; to: string; n: number | null; label: string; sub: string }) {
  return (
    <a className="stage" data-area={area} href={`#${to}`}>
      <span className="top">
        {n === null ? null : <span className="n num">{n}</span>}
        <span className="lbl">{label}</span>
      </span>
      <span className="sub">{sub}</span>
    </a>
  );
}

/** Knock's Button as a link, at the card's size. `primary` is the one black button of its card. */
export function ButtonLink({ to, primary, children, ...rest }: { to: string; primary?: boolean; children: ReactNode; 'aria-label'?: string }) {
  return (
    <Button asChild size="sm" variant={primary ? 'default' : 'outline'} className="tbtn">
      <Link to={to} {...rest}>{children}</Link>
    </Button>
  );
}
