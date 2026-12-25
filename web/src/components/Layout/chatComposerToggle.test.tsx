import { act, fireEvent, render, screen } from '@testing-library/react';
import { MemoryRouter, useLocation } from 'react-router-dom';
import { beforeEach, describe, expect, it, vi } from 'vitest';

/**
 * On the chat page the nav's Chat entry shows and hides the message box;
 * on any other page it opens the chat page, as before.
 */

vi.mock('../../api/client', async (orig) => ({
  ...(await orig<typeof import('../../api/client')>()),
  api: {
    getUltracodeDashboardStatus: vi.fn(async () => ({ enabled: false })),
    listNotifications: vi.fn(async () => ({ notifications: [], pending_count: 0 })),
  },
}));
vi.mock('../../api/websocket', () => ({ ws: { connected: false } }));

const { NavRail } = await import('./NavRail');
const { BottomNav } = await import('./BottomNav');
const { useChatStore, COMPOSER_HIDDEN_KEY } = await import('../../stores/chatStore');
const { MOBILE_QUERY } = await import('../../hooks/useMediaQuery');
const { COMPOSER_REGION_ID } = await import('../Chat/composerToggle');

function LocationProbe() {
  return <output aria-label="Location">{useLocation().pathname}</output>;
}

async function renderNav(nav: 'rail' | 'bottom', path: string) {
  render(
    <MemoryRouter initialEntries={[path]}>
      {nav === 'rail' ? <NavRail /> : <BottomNav />}
      <LocationProbe />
    </MemoryRouter>,
  );
  await act(async () => {});
}

const chat = () => screen.getByRole('button', { name: 'Chat' });
const location = () => screen.getByRole('status', { name: 'Location' }).textContent;
const hidden = () => useChatStore.getState().composerHidden;

/** Run `fn` with the viewport reported as phone-sized. */
async function onPhone(fn: () => Promise<void> | void) {
  const stub = window.matchMedia;
  const spy = vi.spyOn(window, 'matchMedia').mockImplementation(
    (query: string) => ({ ...stub(query), matches: query === MOBILE_QUERY }),
  );
  try {
    await fn();
  } finally {
    spy.mockRestore();
  }
}

beforeEach(() => {
  localStorage.removeItem(COMPOSER_HIDDEN_KEY);
  useChatStore.setState({ composerHidden: false, panelVisible: false });
});

describe('the nav rail Chat entry', () => {
  it('hides and shows the message box on the chat page, without leaving the chat', async () => {
    await renderNav('rail', '/chat/a1b2c3d4');
    expect(chat()).toHaveAttribute('aria-expanded', 'true');
    expect(chat()).toHaveAttribute('aria-controls', COMPOSER_REGION_ID);
    expect(chat()).toHaveAttribute('title', 'Hide the message box');

    fireEvent.click(chat());
    expect(hidden()).toBe(true);
    expect(location()).toBe('/chat/a1b2c3d4');
    expect(chat()).toHaveAttribute('aria-expanded', 'false');
    expect(chat()).toHaveAttribute('title', 'Show the message box');

    fireEvent.click(chat());
    expect(hidden()).toBe(false);
    expect(location()).toBe('/chat/a1b2c3d4');
  });

  it('opens the chat page from another page and leaves the message box as it was', async () => {
    useChatStore.setState({ composerHidden: true });
    await renderNav('rail', '/tasks');
    expect(chat()).not.toHaveAttribute('aria-expanded');
    expect(chat()).toHaveAttribute('title', 'Chat');

    fireEvent.click(chat());
    expect(location()).toBe('/chat');
    expect(hidden()).toBe(true);
  });

  it('keeps the choice for the next page load', async () => {
    await renderNav('rail', '/chat');
    fireEvent.click(chat());
    expect(localStorage.getItem(COMPOSER_HIDDEN_KEY)).toBe('true');
    fireEvent.click(chat());
    expect(localStorage.getItem(COMPOSER_HIDDEN_KEY)).toBe('false');
  });

  it('puts the caret in the message box it shows', async () => {
    vi.useFakeTimers();
    try {
      useChatStore.setState({ composerHidden: true });
      await renderNav('rail', '/chat');
      const box = document.createElement('textarea');
      box.id = 'nerve-chat-input';
      document.body.appendChild(box);

      fireEvent.click(chat());
      act(() => { vi.runAllTimers(); });
      expect(document.activeElement).toBe(box);
      box.remove();
    } finally {
      vi.useRealTimers();
    }
  });
});

describe('the bottom bar Chat entry', () => {
  it('hides and shows the message box on the chat page', async () => {
    await onPhone(async () => {
      await renderNav('bottom', '/chat/a1b2c3d4');
      fireEvent.click(chat());
      expect(hidden()).toBe(true);
      expect(chat()).toHaveAttribute('aria-expanded', 'false');
      fireEvent.click(chat());
      expect(hidden()).toBe(false);
      expect(location()).toBe('/chat/a1b2c3d4');
    });
  });

  it('brings the chat back, box shown, when the side panel covers it', async () => {
    await onPhone(async () => {
      useChatStore.setState({ composerHidden: true, panelVisible: true });
      await renderNav('bottom', '/chat/a1b2c3d4');
      fireEvent.click(chat());
      expect(useChatStore.getState().panelVisible).toBe(false);
      expect(hidden()).toBe(false);
    });
  });

  it('opens the chat page from another page', async () => {
    await onPhone(async () => {
      await renderNav('bottom', '/tasks');
      fireEvent.click(chat());
      expect(location()).toBe('/chat');
      expect(hidden()).toBe(false);
    });
  });
});
