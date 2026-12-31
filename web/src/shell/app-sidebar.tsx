import type { ComponentType, ReactNode, SVGProps } from 'react';
import { NavLink } from 'react-router';
import { CalendarDays, AtSign, Ban, Building2, CircleAlert, CircleCheck, ClipboardCheck, Moon, Search, Send, Sun, Telescope } from 'lucide-react';
import { pollMs, queryKeys, useClient, type SenderState, type ShellSummary } from '@/api';
import { Badge } from '@/components/ui/badge';
import { Button } from '@/components/ui/button';
import { Kbd } from '@/components/ui/kbd';
import {
  Sidebar,
  SidebarContent,
  SidebarFooter,
  SidebarGroup,
  SidebarGroupLabel,
  SidebarHeader,
  SidebarMenu,
  SidebarMenuButton,
  SidebarMenuItem,
} from '@/components/ui/sidebar';
import type { Tone } from '@/lib/status';
import { cn } from '@/lib/utils';
import { useViewQuery } from '@/pending/pending';
import { useTheme } from '@/theme/theme';
import { KTile } from './k-tile';
import { useRecentCompanies } from './recent';
import { usePageSettled } from './settled';

// Hover is a soft wash; the current view is a full wash, a 2px brand bar on the left and a brand icon.
const ITEM =
  "relative h-8 gap-2 px-2 text-sm before:absolute before:inset-y-1.5 before:left-0 before:w-0.5 before:rounded-full hover:bg-sidebar-accent/60 aria-[current=page]:bg-sidebar-accent aria-[current=page]:font-medium aria-[current=page]:hover:bg-sidebar-accent aria-[current=page]:before:bg-brand [&>svg]:text-muted-foreground aria-[current=page]:[&>svg]:text-brand";
const COUNT = 'ml-auto text-xs text-muted-foreground tabular-nums';
const DOT: Record<Tone, string> = {
  ok: 'bg-ok-dot',
  info: 'bg-info-dot',
  warn: 'bg-warn-dot',
  bad: 'bg-bad-dot',
  idle: 'bg-idle-dot',
};

// The footer's words for the sender. The Outbox strip says Running; the footer names the activity.
const SENDER: Record<SenderState, { label: string; tone: Tone }> = {
  running: { label: 'Sending', tone: 'ok' },
  paused_by_you: { label: 'Paused by you', tone: 'idle' },
  paused_hard_block: { label: 'Paused: hard block', tone: 'bad' },
  outside_window: { label: 'Outside the window', tone: 'idle' },
  weekend: { label: 'Weekend', tone: 'idle' },
  signed_out: { label: 'Gmail signed out', tone: 'bad' },
};

const plural = (n: number, one: string, many: string) => `${n} ${n === 1 ? one : many}`;

function NavItem({
  to,
  icon: Icon,
  label,
  described,
  children,
}: {
  to: string;
  icon: ComponentType<SVGProps<SVGSVGElement>>;
  label: string;
  /** What the counts mean, for the link's accessible name. */
  described?: string;
  children?: ReactNode;
}) {
  return (
    <SidebarMenuItem>
      <SidebarMenuButton asChild className={ITEM}>
        <NavLink to={to} aria-label={described ? `${label}, ${described}` : undefined}>
          <Icon aria-hidden />
          <span>{label}</span>
          {children}
        </NavLink>
      </SidebarMenuButton>
    </SidebarMenuItem>
  );
}

function Count({ value, after = false }: { value: number | string; after?: boolean }) {
  return (
    <span aria-hidden className={cn(COUNT, after && 'ml-1.5')}>
      {value}
    </span>
  );
}

function CountBadge({ value, tone, dot = false }: { value: number; tone: 'ok'; dot?: boolean }) {
  return (
    <Badge aria-hidden variant={tone} className="ml-auto h-5 px-1.5 tabular-nums">
      {dot ? <span aria-hidden className={cn('size-1.5 rounded-full', DOT[tone])} /> : null}
      {value}
    </Badge>
  );
}

/** Needs you counts only what truly needs him (an email it holds up, or his own call), so the count is red. */
function ReviewCount({ value }: { value: number }) {
  return (
    <Badge aria-hidden variant="bad" className="ml-auto h-5 px-1.5 tabular-nums">
      {value}
    </Badge>
  );
}

function ViewItems({ s }: { s: ShellSummary | undefined }) {
  const client = useClient();
  const outboxParts = s
    ? [
        s.unhandledReplies > 0 ? plural(s.unhandledReplies, 'reply to handle', 'replies to handle') : '',
        s.draftsToReview > 0 ? plural(s.draftsToReview, 'draft to review', 'drafts to review') : '',
      ].filter(Boolean)
    : [];
  // The same query the Posts page reads: the fit posts he has not marked yet (#341).
  const posts = useViewQuery(queryKeys.posts, () => client.posts(), { pollMs: pollMs.default });
  const freshPosts = (posts.data?.fit ?? []).filter((p) => p.status === 'new').length;
  return (
    <SidebarGroup className="px-0 pt-2 pb-1">
      <nav aria-label="Views">
        <SidebarMenu className="gap-0.5">
          <NavItem to="/" icon={CalendarDays} label="Today" />
          <NavItem to="/browse" icon={Telescope} label="Jobs" />
          <NavItem to="/outbox" icon={Send} label="Outbox" described={outboxParts.join(', ') || undefined}>
            {s && s.unhandledReplies > 0 ? <CountBadge value={s.unhandledReplies} tone="ok" dot /> : null}
            {s && s.draftsToReview > 0 ? <Count value={s.draftsToReview} after={s.unhandledReplies > 0} /> : null}
          </NavItem>
          <NavItem to="/posts" icon={AtSign} label="Posts" described={freshPosts > 0 ? plural(freshPosts, 'new post', 'new posts') : undefined}>
            {freshPosts > 0 ? <Count value={freshPosts} /> : null}
          </NavItem>
          <NavItem to="/needs-you" icon={CircleAlert} label="Needs you" described={s && s.openReviewItems > 0 ? `${s.openReviewItems} open` : undefined}>
            {s && s.openReviewItems > 0 ? <ReviewCount value={s.openReviewItems} /> : null}
          </NavItem>
        </SidebarMenu>
      </nav>
    </SidebarGroup>
  );
}

function ListItems({ s }: { s: ShellSummary | undefined }) {
  return (
    <SidebarGroup className="px-0 pt-2 pb-1">
      <details>
        <summary className="cursor-pointer rounded-md px-2 py-1.5 text-sm text-muted-foreground hover:bg-sidebar-accent/60">More</summary>
        <nav aria-label="More">
          <SidebarMenu className="gap-0.5">
            <NavItem to="/applied" icon={ClipboardCheck} label="Applied" described={s && s.appliedCount > 0 ? `${s.appliedCount}` : undefined}>
              {s && s.appliedCount > 0 ? <Count value={s.appliedCount} /> : null}
            </NavItem>
            <NavItem to="/done" icon={CircleCheck} label="Done" described={s && s.doneCount > 0 ? `${s.doneCount}` : undefined}>
              {s && s.doneCount > 0 ? <Count value={s.doneCount} /> : null}
            </NavItem>
            <NavItem to="/no-go" icon={Ban} label="No-go" described={s && s.noGoCount > 0 ? `${s.noGoCount}` : undefined}>
              {s && s.noGoCount > 0 ? <Count value={s.noGoCount} /> : null}
            </NavItem>
          </SidebarMenu>
        </nav>
      </details>
    </SidebarGroup>
  );
}

function RecentItems() {
  const client = useClient();
  const ids = useRecentCompanies();
  // The names come from the search index, read once the page has settled so it never slows the page's own list.
  const settled = usePageSettled();
  const index = useViewQuery(queryKeys.search, () => client.searchIndex(), { enabled: settled });
  const byId = new Map((index.data?.companies ?? []).map((c) => [c.id, c.name]));
  const items = ids.flatMap((id) => {
    const name = byId.get(id);
    return name === undefined ? [] : [{ id, name }];
  });
  if (items.length === 0) return null;
  return (
    <SidebarGroup className="px-0 pt-2 pb-1">
      <nav aria-label="Recent companies">
        <SidebarGroupLabel className="text-muted-foreground">Recent</SidebarGroupLabel>
        <SidebarMenu className="gap-0.5">
          {items.map(({ id, name }) => (
            <SidebarMenuItem key={id}>
              <SidebarMenuButton asChild className={cn(ITEM, 'h-7 text-[13px] text-muted-foreground aria-[current=page]:text-foreground')}>
                <NavLink to={`/companies/${id}`}>
                  <Building2 aria-hidden />
                  <span>{name}</span>
                </NavLink>
              </SidebarMenuButton>
            </SidebarMenuItem>
          ))}
        </SidebarMenu>
      </nav>
    </SidebarGroup>
  );
}

function Footer({ s }: { s: ShellSummary | undefined }) {
  if (!s) return null;
  const sender = SENDER[s.sending.state];
  return (
    <SidebarFooter className="gap-2.5 border-t border-sidebar-border p-4 text-xs text-muted-foreground">
      <div className="flex h-5 items-center gap-2">
        <span
          data-testid="sender-dot"
          aria-hidden
          className={cn('size-2 rounded-full', DOT[sender.tone], s.sending.state === 'running' && 'ripple')}
        />
        <span className="font-medium text-foreground">{sender.label}</span>
      </div>
    </SidebarFooter>
  );
}

export function AppSidebar({ onSearch }: { onSearch?: () => void }) {
  const client = useClient();
  const { resolved, toggle } = useTheme();
  const shell = useViewQuery(queryKeys.shell, () => client.shell(), { pollMs: pollMs.default });
  const s = shell.data;

  return (
    <Sidebar>
      <SidebarHeader className="gap-1 px-2 pt-3 pb-0">
        <div className="flex h-8 items-center justify-between pr-1 pl-2">
          <span className="flex items-center gap-2 font-semibold">
            <KTile />
            Knock
          </span>
          <Button variant="ghost" size="icon-sm" className="size-7" aria-label="Switch theme" onClick={toggle}>
            {resolved === 'dark' ? <Sun aria-hidden /> : <Moon aria-hidden />}
          </Button>
        </div>
        <button
          type="button"
          onClick={onSearch}
          aria-haspopup="dialog"
          className="mt-2 mb-1 flex h-8 items-center gap-2 rounded-md border border-input bg-background px-2 text-left text-[13px] text-muted-foreground shadow-xs outline-none focus-visible:ring-2 focus-visible:ring-sidebar-ring"
        >
          <Search aria-hidden className="size-4" />
          Search
          <Kbd className="ml-auto">⌘K</Kbd>
        </button>
      </SidebarHeader>
      <SidebarContent className="gap-0 px-2">
        <ViewItems s={s} />
        <ListItems s={s} />
        <RecentItems />
      </SidebarContent>
      <Footer s={s} />
    </Sidebar>
  );
}
