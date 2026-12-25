// The Chat entry of the nav (rail and bottom bar) shows and hides the message
// box while a chat is open, to read more of the transcript. Elsewhere it
// opens the chat page, as every other entry opens its page.

import { useChatStore } from '../../stores/chatStore';
import { isMobileViewport } from '../../hooks/useMediaQuery';

/** id of the block around the composer, for the nav entry's aria-controls. */
export const COMPOSER_REGION_ID = 'nerve-composer';

export const HIDE_COMPOSER_LABEL = 'Hide the message box';
export const SHOW_COMPOSER_LABEL = 'Show the message box';

/** The nav's Chat entry, pressed while the chat page is open. */
export function pressChatOnChatPage(): void {
  const chat = useChatStore.getState();
  // On a phone the side panel covers the chat column: the press brings the
  // chat back, with its message box, rather than hiding a box nobody sees.
  if (chat.panelVisible && isMobileViewport()) {
    chat.togglePanel();
    chat.showComposer();
    return;
  }
  const wasHidden = chat.composerHidden;
  chat.toggleComposer();
  // Shown to write in. Not on a phone, where focus would raise the keyboard
  // over the transcript.
  if (wasHidden && !isMobileViewport()) {
    setTimeout(() => document.getElementById('nerve-chat-input')?.focus(), 0);
  }
}
