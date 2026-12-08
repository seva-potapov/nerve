import { render, screen } from '@testing-library/react';
import type { ReactNode } from 'react';
import userEvent from '@testing-library/user-event';
import { beforeEach, describe, expect, it, vi } from 'vitest';
import type { CompactSummary } from '../../api/client';
import { ApiError } from '../../api/hosted';
import type { CompactBlockData } from '../../types/chat';
import { hydrateMessage } from '../../utils/hydrateMessage';
import { MessageChatContext } from './messageChat';

vi.mock('../../api/client', async (orig) => ({
  ...(await orig<typeof import('../../api/client')>()),
  api: { getCompactSummary: vi.fn() },
}));

const { api } = await import('../../api/client');
const { CompactDivider } = await import('./CompactDivider');
const { compactLabel } = await import('./compactLabel');
const { AssistantMessage } = await import('./AssistantMessage');

const getSummary = vi.mocked(api.getCompactSummary);

const BLOCK: CompactBlockData = {
  type: 'compact', trigger: 'auto', pre_tokens: 991_200, post_tokens: 25_000,
  duration_ms: 33_400, uuid: 'cb-1',
};
const SUMMARY: CompactSummary = {
  session_id: 'chat-a', uuid: 'cb-1', summary: 'Summary:\n1. **The ask**: fix the build.',
  trigger: 'auto', pre_tokens: 991_200, post_tokens: 25_000, duration_ms: 33_400,
  timestamp: '2026-12-01T10:00:00.000Z',
};

function inChat(node: ReactNode, chat: string | null = 'chat-a') {
  return <MessageChatContext.Provider value={chat}>{node}</MessageChatContext.Provider>;
}

beforeEach(() => {
  getSummary.mockReset();
});

describe('compactLabel', () => {
  it('names the trigger, the tokens before and after, and the time it took', () => {
    expect(compactLabel(BLOCK)).toBe('Compacted (auto) · 991.2k → 25.0k tokens · 33 s');
  });

  it('leaves out what the runtime did not report', () => {
    expect(compactLabel({ type: 'compact' })).toBe('Compacted');
    expect(compactLabel({ type: 'compact', trigger: 'manual', pre_tokens: 400, post_tokens: null }))
      .toBe('Compacted (manual)');
    expect(compactLabel({ type: 'compact', duration_ms: 200 })).toBe('Compacted · 1 s');
  });
});

describe('CompactDivider', () => {
  it('shows the figures and fetches nothing until Show summary is clicked', () => {
    render(inChat(<CompactDivider block={BLOCK} />));
    expect(screen.getByText('Compacted (auto) · 991.2k → 25.0k tokens · 33 s')).toBeInTheDocument();
    expect(screen.getByRole('button', { name: 'Show summary' })).toHaveAttribute('aria-expanded', 'false');
    expect(getSummary).not.toHaveBeenCalled();
  });

  it('fetches the summary once, and Hide folds it without fetching again', async () => {
    getSummary.mockResolvedValue(SUMMARY);
    render(inChat(<CompactDivider block={BLOCK} />));

    await userEvent.click(screen.getByRole('button', { name: 'Show summary' }));
    expect(await screen.findByText('The ask')).toBeInTheDocument();
    expect(getSummary).toHaveBeenCalledTimes(1);
    expect(getSummary).toHaveBeenCalledWith('chat-a', 'cb-1');

    await userEvent.click(screen.getByRole('button', { name: 'Hide' }));
    expect(screen.queryByText('The ask')).toBeNull();
    await userEvent.click(screen.getByRole('button', { name: 'Show summary' }));
    expect(screen.getByText('The ask')).toBeInTheDocument();
    expect(getSummary).toHaveBeenCalledTimes(1);
  });

  it('says so when the summary cannot be read', async () => {
    getSummary.mockRejectedValue(new ApiError(404, JSON.stringify({
      detail: { code: 'no_transcript', message: 'This session has no runtime transcript.' },
    })));
    render(inChat(<CompactDivider block={BLOCK} />));
    await userEvent.click(screen.getByRole('button', { name: 'Show summary' }));
    expect(await screen.findByText('Summary not available')).toBeInTheDocument();
  });

  it('offers no summary without a compaction id or a chat', () => {
    const { unmount } = render(inChat(<CompactDivider block={{ ...BLOCK, uuid: null }} />));
    expect(screen.queryByRole('button')).toBeNull();
    unmount();
    render(inChat(<CompactDivider block={BLOCK} />, null));
    expect(screen.queryByRole('button')).toBeNull();
  });
});

describe('the stored divider of a Compact', () => {
  const raw = {
    id: 7, role: 'assistant', session_id: 'chat-a', content: '', created_at: '2026-12-01 10:00:00',
    blocks: [{ type: 'compact', trigger: 'manual', pre_tokens: 35177, post_tokens: 2300, duration_ms: null, uuid: 'cb-2' }],
  };

  it('shows as the divider alone, and loading the history fetches no summary', () => {
    const { container } = render(inChat(<AssistantMessage message={hydrateMessage(raw)} />));
    expect(container.querySelector('[data-role="compact-marker"]')).not.toBeNull();
    expect(container.querySelector('[data-role="assistant"]')).toBeNull();
    expect(screen.getByText('Compacted (manual) · 35.2k → 2.3k tokens')).toBeInTheDocument();
    expect(getSummary).not.toHaveBeenCalled();
  });

  it('a reply around a compaction keeps its avatar', () => {
    const message = hydrateMessage({
      ...raw, content: 'Done.',
      blocks: [{ type: 'text', content: 'Reading.' }, raw.blocks[0], { type: 'text', content: 'Done.' }],
    });
    const { container } = render(inChat(<AssistantMessage message={message} />));
    expect(container.querySelector('[data-role="assistant"]')).not.toBeNull();
    expect(screen.getByRole('button', { name: 'Show summary' })).toBeInTheDocument();
    expect(getSummary).not.toHaveBeenCalled();
  });
});
