import { useContext, useState } from 'react';
import { api, type CompactSummary } from '../../api/client';
import type { CompactBlockData } from '../../types/chat';
import { Minimize2 } from '../ui/icons';
import { compactLabel } from './compactLabel';
import { MarkdownContent } from './MarkdownContent';
import { MessageChatContext } from './messageChat';

const PILL = 'inline-flex items-center gap-1 px-2 py-0.5 rounded-full border border-border bg-surface';

type Loaded =
  | { state: 'idle' }
  | { state: 'loading' }
  | { state: 'done'; summary: CompactSummary }
  | { state: 'error' };

/**
 * The divider where the runtime compacted the conversation. The summary that
 * replaced the history is not part of the chat's history: **Show summary**
 * fetches it once from the runtime's transcript, and **Hide** folds it away
 * again without dropping it.
 */
export function CompactDivider({ block }: { block: CompactBlockData }) {
  const chat = useContext(MessageChatContext);
  const [open, setOpen] = useState(false);
  const [loaded, setLoaded] = useState<Loaded>({ state: 'idle' });
  const canShow = !!block.uuid && !!chat;

  const toggle = () => {
    if (open) {
      setOpen(false);
      return;
    }
    setOpen(true);
    if (loaded.state !== 'idle' || !canShow) return;
    setLoaded({ state: 'loading' });
    api.getCompactSummary(chat!, block.uuid!).then(
      summary => setLoaded({ state: 'done', summary }),
      () => setLoaded({ state: 'error' }),
    );
  };

  return (
    <div className="my-1.5" data-role="compact-divider">
      <div className="flex items-center gap-1.5 text-xs text-text-muted">
        <span className="h-px flex-1 bg-border" />
        <span className={PILL}>
          <Minimize2 size={11} aria-hidden="true" />
          {compactLabel(block)}
        </span>
        {canShow && (
          <button
            type="button"
            onClick={toggle}
            aria-expanded={open}
            className="px-1.5 py-0.5 rounded text-accent hover:bg-surface-hover cursor-pointer transition-colors"
          >
            {open ? 'Hide' : 'Show summary'}
          </button>
        )}
        <span className="h-px flex-1 bg-border" />
      </div>
      {open && (
        <div className="mt-1.5 max-h-96 overflow-y-auto rounded-lg border border-border bg-surface px-3 py-2 text-sm">
          {loaded.state === 'loading' && <span className="text-text-muted">Loading summary…</span>}
          {loaded.state === 'error' && <span className="text-text-muted">Summary not available</span>}
          {loaded.state === 'done' && <MarkdownContent content={loaded.summary.summary} />}
        </div>
      )}
    </div>
  );
}
