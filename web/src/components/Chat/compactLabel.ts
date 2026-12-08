import type { CompactBlockData } from '../../types/chat';
import { formatTokens } from './contextUsage';

/** "Compacted (auto) · 991.2k → 25.0k tokens · 33 s", leaving out what the
 *  runtime did not report. */
export function compactLabel(block: CompactBlockData): string {
  const parts = [block.trigger ? `Compacted (${block.trigger})` : 'Compacted'];
  if (block.pre_tokens != null && block.post_tokens != null) {
    parts.push(`${formatTokens(block.pre_tokens)} → ${formatTokens(block.post_tokens)} tokens`);
  }
  if (block.duration_ms != null) {
    parts.push(`${Math.max(1, Math.round(block.duration_ms / 1000))} s`);
  }
  return parts.join(' · ');
}
