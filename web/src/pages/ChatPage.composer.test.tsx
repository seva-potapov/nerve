import { act, fireEvent, render, waitFor } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { MemoryRouter, Route, Routes } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';

/**
 * The message box hidden with the nav's Chat entry: out of sight but still
 * mounted, so what it holds stays; and back in sight whenever something puts
 * text into it, a new chat opens, or the focus shortcut asks for it.
 */

const mocks = vi.hoisted(() => ({ calls: {} as Record<string, unknown> }));

vi.mock('../api/client', async (orig) => ({
  ...(await orig<typeof import('../api/client')>()),
  api: new Proxy(mocks.calls, {
    get: (target, key: string) => (target[key] ??= vi.fn(async () => ({}))),
  }),
}));
vi.mock('../api/websocket', () => ({
  ws: {
    sendMessage: vi.fn(() => 'sent'), switchSession: vi.fn(), send: vi.fn(), connect: vi.fn(), disconnect: vi.fn(),
    subscribeAgent: vi.fn(() => 'sent'), unsubscribeAgent: vi.fn(() => 'sent'), onOpen: vi.fn(() => () => {}),
    onMessage: vi.fn(() => () => {}), stopSession: vi.fn(), takePendingMessages: vi.fn(() => []),
  },
}));

const { ws } = await import('../api/websocket');
const { useChatStore, COMPOSER_HIDDEN_KEY } = await import('../stores/chatStore');
const { useAgentStore } = await import('../stores/agentStore');
const { ChatPage } = await import('./ChatPage');
const { COMPOSER_REGION_ID } = await import('../components/Chat/composerToggle');
const { isMac } = await import('../utils/keyboard');
const { focusComposer } = await import('../components/Chat/agents/agentActions');

const SESSION = 'a1b2c3d4';
const session = {
  id: SESSION, title: 'Triage the inbox', source: 'web', updated_at: '2026-08-05T02:00:00Z', backend: 'claude',
};

beforeEach(() => {
  vi.clearAllMocks();
  localStorage.removeItem(COMPOSER_HIDDEN_KEY);
  Object.assign(mocks.calls, {
    listSessions: vi.fn(async () => ({
      sessions: [session], archived_count: 0, system_count: 0, has_more: false, next_offset: 1,
    })),
    getMessages: vi.fn(async () => ({ messages: [] })),
    getModifiedFiles: vi.fn(async () => ({ files: [], summary: {} })),
    listActors: vi.fn(async () => ({ actors: [] })),
    listTaskStatuses: vi.fn(async () => ({ statuses: [] })),
    getSessionTasks: vi.fn(async () => ({ tasks: [] })),
  });
  useChatStore.setState({
    sessions: [], activeSession: '', missingSession: null, messages: [], virtualSession: null, drafts: {},
    quoteDrafts: {}, panels: [], activePanelId: null, panelVisible: false,
    sessionTasks: null, sessionTasksFailed: false, composerHidden: true,
    loadModels: vi.fn(async () => {}),
  });
});

async function openSession() {
  render(
    <MemoryRouter initialEntries={[`/chat/${SESSION}`]}>
      <Routes><Route path="/chat/:sessionId?" element={<ChatPage />} /></Routes>
    </MemoryRouter>,
  );
  await waitFor(() => expect(ws.switchSession).toHaveBeenCalledWith(SESSION));
  await waitFor(() => expect(useChatStore.getState().loading).toBe(false));
}

const region = () => document.getElementById(COMPOSER_REGION_ID)!;
const box = () => document.getElementById('nerve-chat-input') as HTMLTextAreaElement;
const shown = () => !region().classList.contains('hidden');

describe('the hidden message box', () => {
  it('is out of sight but keeps what was typed', async () => {
    useChatStore.setState({ composerHidden: false });
    await openSession();
    expect(shown()).toBe(true);
    await userEvent.type(box(), 'half a thought');

    act(() => useChatStore.getState().toggleComposer());
    expect(shown()).toBe(false);
    expect(box()).toBeInTheDocument();

    act(() => useChatStore.getState().toggleComposer());
    expect(shown()).toBe(true);
    expect(box()).toHaveValue('half a thought');
  });

  it('comes back for a quote card', async () => {
    await openSession();
    expect(shown()).toBe(false);
    act(() => useChatStore.getState().addQuote('the line to ask about', 'question'));
    expect(shown()).toBe(true);
    expect(localStorage.getItem(COMPOSER_HIDDEN_KEY)).toBe('false');
  });

  it('comes back for text another surface puts in (Follow up…, Relaunch…)', async () => {
    await openSession();
    act(() => useAgentStore.getState().prefillComposer('Follow up on build-chart', 'append'));
    expect(shown()).toBe(true);
    expect(box()).toHaveValue('Follow up on build-chart');
  });

  it('stays hidden for an offer, which goes in only quietly', async () => {
    await openSession();
    await act(async () => { await useAgentStore.getState().offerToComposer('a suggestion'); });
    expect(shown()).toBe(false);
  });

  it('comes back for a new chat', async () => {
    await openSession();
    await act(async () => { await useChatStore.getState().createSession(); });
    expect(useChatStore.getState().composerHidden).toBe(false);
  });

  it('comes back, with the caret in it, when the Agents panel hands focus back', async () => {
    await openSession();
    act(() => focusComposer());
    expect(shown()).toBe(true);
    await waitFor(() => expect(document.activeElement).toBe(box()));
  });

  it('comes back, with the caret in it, for the focus shortcut', async () => {
    await openSession();
    fireEvent.keyDown(document, {
      key: ';', code: 'Semicolon', shiftKey: true, metaKey: isMac, ctrlKey: !isMac,
    });
    expect(shown()).toBe(true);
    await waitFor(() => expect(document.activeElement).toBe(box()));
  });
});
