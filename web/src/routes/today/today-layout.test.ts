/// <reference types="node" />
import { readFileSync } from 'node:fs';
import path from 'node:path';

// The layout rules are read as text: jsdom has no layout, so the e2e checks the measured edges at 1440, 1920 and 2560.
const css = readFileSync(path.resolve(import.meta.dirname, 'today.css'), 'utf8');

/** The body of the first rule for `selector` inside `scope` (the whole file, or one media block). */
function rule(scope: string, selector: string): string {
  const start = scope.indexOf(`${selector} {`);
  if (start < 0) throw new Error(`No ${selector} rule`);
  return scope.slice(start, scope.indexOf('}', start));
}

/** The text of the media block that opens with `query`, up to its closing brace at the start of a line. */
function media(query: string): string {
  const start = css.indexOf(`@media ${query} {`);
  if (start < 0) throw new Error(`No @media ${query}`);
  return css.slice(start, css.indexOf('\n}', start));
}

describe('Today fills the window', () => {
  it('has no max width, only the page padding', () => {
    const today = rule(css, '.today');
    expect(today).not.toMatch(/max-width/);
    expect(today).toMatch(/padding: 24px 24px 48px/);
  });

  it('keeps the two columns and the paired strip boxes from 1181 to 1799 px, Apply today full width under the first pair', () => {
    expect(rule(css, '.today .board')).toMatch(/grid-template-columns: minmax\(0, 7fr\) minmax\(0, 5fr\); grid-template-areas: 's s' 'r d' 'a a' 'i b'/);
    expect(rule(css, '.today .sbox')).toMatch(/display: grid; grid-template-columns: repeat\(2, minmax\(0, 1fr\)\)/);
    expect(rule(css, '.today .ivgrid')).toMatch(/repeat\(3, minmax\(0, 1fr\)\)/);
  });

  it('goes to four tracks at 1800 px: Replies, Drafts and Broken side by side, Apply today and Interview prep full width below', () => {
    const wide = media('(min-width: 1800px)');
    expect(rule(wide, '.today .board')).toMatch(/grid-template-columns: repeat\(4, minmax\(0, 1fr\)\); grid-template-areas: 's s s s' 'r r d b' 'a a a a' 'i i i i'/);
    expect(rule(wide, '.today .sbox')).toMatch(/display: contents/);
    expect(rule(wide, '.today .stage')).toMatch(/border: 1px solid var\(--border\); border-radius: 10px/);
    expect(rule(wide, '.today .ivgrid')).toMatch(/repeat\(4, minmax\(0, 1fr\)\)/);
  });

  it('caps the quoted reply, not the card', () => {
    expect(rule(css, '.today .reply .quote')).toMatch(/max-width: 60ch/);
  });

  it('still drops to one column at 1180 px and below', () => {
    expect(rule(media('(max-width: 1180px)'), '.today .board')).toMatch(/grid-template-columns: minmax\(0, 1fr\); grid-template-areas: 's' 'r' 'a' 'i' 'd' 'b'/);
  });

  it('starts the fact and when of an Apply today row under the strip box of the second column, then of the third track', () => {
    expect(rule(css, '.today .apply')).toMatch(/calc\(\(100% \+ 2px \+ 2 \* var\(--pad\) - var\(--gutter\)\) \* 7 \/ 12 \+ var\(--gutter\) - var\(--mark\)\)/);
    expect(rule(media('(min-width: 1800px)'), '.today .apply')).toMatch(/calc\(\(100% \+ 2px \+ 2 \* var\(--pad\) - 3 \* var\(--gutter\)\) \/ 2 \+ 2 \* var\(--gutter\) - var\(--mark\)\)/);
  });
});
