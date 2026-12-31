import type { Id, IsoTime, PostRow, PostSearch, PostsView } from '../types';

/*
 * Sample Posts (#341): founders' hiring posts from DMtheFounder and two X links he pasted. Fit rows cover each mark,
 * a copy of another author's post and a pasted post that names none of his roles; Other has the reasons the rules give.
 */

const ago = (asOf: IsoTime, minutes: number): IsoTime => new Date(Date.parse(asOf) - minutes * 60_000).toISOString().replace('.000Z', 'Z');

const search = (label: string, q: string): PostSearch => ({ label, url: `https://x.com/search?q=${encodeURIComponent(q)}&f=live` });

export const POST_SEARCHES: PostSearch[] = [
  search('Founding engineer', '("founding engineer" OR "first engineer") (hiring OR "DM me") -is:retweet -is:reply lang:en'),
  search("I'm hiring, DM me", '("I\'m hiring" OR "we\'re hiring") (engineer OR SWE) ("DM me" OR "reach out") -is:retweet lang:en'),
  search('New grad', '("new grad" OR "recent grad" OR "junior engineer") hiring engineer -is:retweet lang:en'),
];

function row(asOf: IsoTime, leadId: Id, p: Partial<PostRow> & Pick<PostRow, 'source' | 'title' | 'text'>, minutes: number): PostRow {
  return {
    leadId, url: '', postUrl: null, authorHandle: null, authorName: null, authorRole: null, companyName: null, companyWebsite: null, companyId: null,
    location: null, postedAt: ago(asOf, minutes), firstSeen: ago(asOf, Math.max(minutes - 20, 0)), verdict: 'fit', why: 'Software role.', warning: '',
    status: 'new', statusAt: null, copyOfHandle: null, ...p,
  };
}

/** The sample view at `asOf`. `knownCompany` is a fixture company the first post links to; `empty` has no posts and no read yet. */
export function buildPosts(asOf: IsoTime, knownCompany: Id | null, empty = false): PostsView {
  if (empty) return { asOf, fit: [], other: [], otherCount: 0, searches: POST_SEARCHES, poll: null };
  const fit: PostRow[] = [
    row(asOf, 501, {
      source: 'dmtf', url: 'https://dmthefounder.com/roles/browserbase-founding-engineer', postUrl: 'https://x.com/madeupfounder/status/1863000000000000001',
      title: 'Founding Engineer', text: 'We are hiring our next engineers in SF. New grads welcome. DM me with one thing you built and why it was hard.',
      authorHandle: 'madeupfounder', authorName: 'Pavel Madeup', authorRole: 'Founder and CEO', companyName: 'Browserbase', companyWebsite: 'https://browserbase.com',
      companyId: knownCompany, location: 'San Francisco',
    }, 42),
    row(asOf, 504, {
      source: 'x_clip', url: 'https://x.com/devrel_dan/status/1863000000000000004', postUrl: 'https://x.com/devrel_dan/status/1863000000000000004',
      title: 'We are hiring our next engineers in SF', text: 'We are hiring our next engineers in SF. New grads welcome. DM me with one thing you built and why it was hard.',
      authorHandle: 'devrel_dan', authorName: 'Dan Ruiz', warning: "Copy of @madeupfounder's post.", copyOfHandle: 'madeupfounder', why: 'You pasted this post.',
    }, 95),
    row(asOf, 502, {
      source: 'dmtf', url: 'https://dmthefounder.com/roles/tessellate-backend', postUrl: 'https://x.com/mayachen/status/1863000000000000002',
      title: 'Backend Engineer', text: 'Tessellate is 4 people building a database for agents. Looking for a backend engineer who likes Postgres internals. Remote in the US is fine. Send me a repo and a sentence about it.',
      authorHandle: 'mayachen', authorName: 'Maya Chen', authorRole: 'Co-founder and CTO', companyName: 'Tessellate', companyWebsite: 'tessellate.dev',
      location: 'Remote', status: 'dm_sent', statusAt: ago(asOf, 30), why: 'Backend role.',
    }, 60 * 5),
    row(asOf, 505, {
      source: 'x_clip', url: 'https://x.com/sam_builds/status/1863000000000000005', postUrl: 'https://x.com/sam_builds/status/1863000000000000005',
      title: 'Looking for a few people to help us grow in the new year', text: 'Looking for a few people to help us grow in the new year. If you love talking to customers, reach out.',
      authorHandle: 'sam_builds', authorName: 'Sam Okafor', warning: 'No software role named in the post.', why: 'You pasted this post.',
    }, 60 * 20),
    row(asOf, 503, {
      source: 'dmtf', url: 'https://dmthefounder.com/roles/lumen-fullstack', postUrl: null,
      title: 'Full Stack Engineer', text: 'Lumen helps clinics schedule nurses. Next.js and Python. Our first hire out of school started last month.',
      authorHandle: 'lumenhq_jo', authorName: 'Jo Park', authorRole: 'Founder', companyName: 'Lumen Health', companyWebsite: 'https://lumen.health',
      location: 'New York', status: 'skipped', statusAt: ago(asOf, 60 * 3), why: 'Fullstack role.',
    }, 60 * 30),
  ];
  const other: PostRow[] = [
    row(asOf, 511, {
      source: 'dmtf', url: 'https://dmthefounder.com/roles/brightpath-designer', title: 'Founding Product Designer', text: 'Own the design of our first product.',
      authorHandle: 'brightpath_amy', authorName: 'Amy Lin', companyName: 'Brightpath', location: 'Austin', verdict: 'other', why: 'Not one of your roles (designer).',
    }, 80),
    row(asOf, 512, {
      source: 'dmtf', url: 'https://dmthefounder.com/roles/kora-backend', title: 'Backend Engineer', text: 'Payments for small shops across West Africa.',
      authorHandle: 'tunde_o', authorName: 'Tunde Ola', companyName: 'Kora', location: 'Lagos', verdict: 'other', why: 'Outside the US: Lagos.',
    }, 60 * 9),
  ];
  return { asOf, fit, other, otherCount: other.length, searches: POST_SEARCHES, poll: { at: ago(asOf, 12), ok: true, line: 'leads: read 10, added 2 (1 fit)' } };
}

/** `https://x.com/<handle>/status/<id>` from a pasted link, or null when it is not one post on X (the API's own rule, kept simple). */
export function clipOf(url: string): { url: string; handle: string; id: string } | null {
  let u: URL;
  try {
    u = new URL(url.trim());
  } catch {
    return null;
  }
  if (!['x.com', 'www.x.com', 'mobile.x.com', 'twitter.com', 'www.twitter.com', 'mobile.twitter.com'].includes(u.hostname)) return null;
  const m = /^\/(\w{1,15})\/status\/(\d+)/.exec(u.pathname);
  if (!m?.[1] || !m[2]) return null;
  return { url: `https://x.com/${m[1]}/status/${m[2]}`, handle: m[1], id: m[2] };
}
