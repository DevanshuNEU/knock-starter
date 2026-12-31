import { describe, expect, it } from 'vitest';
import { siteName } from './data';

describe('siteName', () => {
  it('names the once-a-day readers in plain words', () => {
    expect(siteName('careers_site')).toBe('Company careers sites');
    expect(siteName('jobvite')).toBe('Jobvite');
    expect(siteName('workday')).toBe('Workday');
  });
});
