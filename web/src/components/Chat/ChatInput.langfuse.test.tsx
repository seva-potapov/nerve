import { act, render, screen, within } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';

/**
 * `/langfuse [on|off]` in the composer: without an argument the server's
 * answer in a dialog; with one, the chat's switch through the store (as the
 * header's switch), only where there is a switch to turn.
 */

vi.mock('../../api/client', async (orig) => ({
  ...(await orig<typeof import('../../api/client')>()),
  api: new Proxy({} as Record<string, unknown>, {
    get: (target, key: string) => (target[key] ??= vi.fn(async () => ({}))),
  }),
}));
vi.mock('../../api/websocket', () => ({
  ws: {
    sendMessage: vi.fn(() => 'sent'), switchSession: vi.fn(), send: vi.fn(), connect: vi.fn(),
    takePendingMessages: vi.fn(() => []),
  },
}));

const { api } = await import('../../api/client');
const { useChatStore } = await import('../../stores/chatStore');
const { useUIStore } = await import('../../stores/uiStore');
const { resetCommandStore } = await import('../../stores/commandStore');
const { ChatInput } = await import('./ChatInput');
const { LANGFUSE_TEXT } = await import('./slashCommandRunner');

const onSend = vi.fn();

async function renderComposer() {
  render(<ChatInput onSend={onSend} onStop={vi.fn(async () => {})} isStreaming={false} onNavigate={vi.fn()} />);
  await act(async () => {});
}

const textbox = () => screen.getByRole('textbox') as HTMLTextAreaElement;
const status = () => screen.getByRole('status');

function observability(langfuse: Record<string, unknown>) {
  vi.mocked(api.getObservabilityStatus).mockResolvedValue({
    langfuse: {
      enabled: true, host: 'https://lf.example', project_id: 'p1', auth_ok: true,
      last_flush_at: null, usage_rewriter: true, mode: 'opt_in', ...langfuse,
    },
  } as Awaited<ReturnType<typeof api.getObservabilityStatus>>);
}

function session(fields: Record<string, unknown> = {}) {
  useChatStore.setState({
    sessions: [{
      id: 's1', title: 'Chat', source: 'web', updated_at: '2026-11-20T10:00:00Z',
      backend: 'claude', model: 'claude-opus-5', sdk_session_id: 'n1', langfuse_trace: false, ...fields,
    }],
  });
}

beforeEach(() => {
  onSend.mockClear();
  vi.mocked(api.updateSession).mockReset();
  vi.mocked(api.getCommandText).mockReset();
  vi.mocked(api.getObservabilityStatus).mockReset();
  resetCommandStore();
  useUIStore.setState({ commandOutput: null });
  useChatStore.setState({
    activeSession: 's1', drafts: {}, messages: [], virtualSession: null, quotes: [], isStreaming: false,
    contextUsage: null, availableModels: [], modelDefaults: { claude: 'claude-opus-5' },
    loadModels: vi.fn(async () => {}),
  });
  session();
  observability({});
  vi.spyOn(window, 'matchMedia').mockImplementation((query: string) => ({
    matches: false, media: query, onchange: null, addListener: () => {}, removeListener: () => {},
    addEventListener: () => {}, removeEventListener: () => {}, dispatchEvent: () => false,
  }));
});

afterEach(() => {
  vi.restoreAllMocks();
});

describe('/langfuse', () => {
  it('shows the server\'s answer without an argument', async () => {
    vi.mocked(api.getCommandText).mockResolvedValue({ text: 'Langfuse tracing is off for this session' });
    const user = userEvent.setup();
    await renderComposer();
    await user.type(textbox(), '/langfuse{Enter}');
    expect(api.getCommandText).toHaveBeenCalledWith('langfuse', 's1');
    expect(useUIStore.getState().commandOutput).toEqual({
      title: '/langfuse', text: 'Langfuse tracing is off for this session',
    });
    expect(api.updateSession).not.toHaveBeenCalled();
    expect(onSend).not.toHaveBeenCalled();
  });

  it('turns the switch on through the store, so the header follows', async () => {
    vi.mocked(api.updateSession).mockResolvedValue({ id: 's1', langfuse_trace: true });
    const user = userEvent.setup();
    await renderComposer();
    await user.type(textbox(), '/langfuse On{Enter}');
    expect(api.updateSession).toHaveBeenCalledWith('s1', { langfuse_trace: true });
    expect(await within(status()).findByText(LANGFUSE_TEXT.on)).toBeInTheDocument();
    expect(useChatStore.getState().sessions[0].langfuse_trace).toBe(true);
  });

  it('turns it off', async () => {
    session({ langfuse_trace: true });
    vi.mocked(api.updateSession).mockResolvedValue({ id: 's1', langfuse_trace: false });
    const user = userEvent.setup();
    await renderComposer();
    await user.type(textbox(), '/langfuse off{Enter}');
    expect(api.updateSession).toHaveBeenCalledWith('s1', { langfuse_trace: false });
    expect(await within(status()).findByText(LANGFUSE_TEXT.off)).toBeInTheDocument();
  });

  it('says when it is already so', async () => {
    const user = userEvent.setup();
    await renderComposer();
    await user.type(textbox(), '/langfuse off{Enter}');
    expect(await within(status()).findByText('Already off.')).toBeInTheDocument();
    expect(api.updateSession).not.toHaveBeenCalled();
  });

  it.each([
    ['Langfuse is off', { enabled: false }, {}, LANGFUSE_TEXT.disabled],
    ['every session is traced', { mode: 'all' }, {}, LANGFUSE_TEXT.everySession],
    ['a Codex chat', {}, { backend: 'codex' }, LANGFUSE_TEXT.codex],
  ])('turns nothing when %s', async (_name, langfuse, row, said) => {
    observability(langfuse);
    session(row);
    const user = userEvent.setup();
    await renderComposer();
    await user.type(textbox(), '/langfuse on{Enter}');
    expect(await within(status()).findByText(said)).toBeInTheDocument();
    expect(api.updateSession).not.toHaveBeenCalled();
  });

  it('names the arguments it takes', async () => {
    const user = userEvent.setup();
    await renderComposer();
    await user.type(textbox(), '/langfuse maybe{Enter}');
    expect(await within(status()).findByText(LANGFUSE_TEXT.usage)).toBeInTheDocument();
    expect(api.updateSession).not.toHaveBeenCalled();
    expect(onSend).not.toHaveBeenCalled();
  });

  it('says so when the server refuses', async () => {
    vi.mocked(api.updateSession).mockRejectedValue(new Error('500: {"detail":"boom"}'));
    const user = userEvent.setup();
    await renderComposer();
    await user.type(textbox(), '/langfuse on{Enter}');
    expect(await within(status()).findByText('Could not change Langfuse tracing.')).toBeInTheDocument();
    expect(useChatStore.getState().sessions[0].langfuse_trace).toBe(false);
  });

  it('waits for the first message of a new chat', async () => {
    useChatStore.setState({ virtualSession: { id: 's1' } as never });
    const user = userEvent.setup();
    await renderComposer();
    await user.type(textbox(), '/langfuse on{Enter}');
    expect(await within(status()).findByText('Send a message first: a new chat is not traced until then.')).toBeInTheDocument();
    expect(api.updateSession).not.toHaveBeenCalled();
  });
});
