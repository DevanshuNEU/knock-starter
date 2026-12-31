import type { AccountStatus, SendingStatus } from '@/api';

/** The first account that sends and holds its own hard block. The API refuses a resume without an acknowledgement
 * while one exists, whatever the strip's overall state says (his Pause button can sit on top of it). */
export function blockedAccount(s: SendingStatus): AccountStatus | undefined {
  return s.accounts.find((a) => a.sends && a.state === 'paused_hard_block');
}

/** True when a resume needs his acknowledgement: the overall state is a hard block, or an account holds one. */
export function holdsHardBlock(s: SendingStatus): boolean {
  return s.state === 'paused_hard_block' || blockedAccount(s) !== undefined;
}
