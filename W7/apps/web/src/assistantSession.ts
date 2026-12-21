const sessionKey = "career.assistant.session";
let sessionInTab: string | null = null;

export function readAssistantSession(): string | null {
  try {
    sessionInTab = localStorage.getItem(sessionKey);
  } catch {
    // Reuse the session in this tab when the browser blocks local storage.
  }
  return sessionInTab;
}

export function storeAssistantSession(sessionId: string | null): void {
  sessionInTab = sessionId;
  try {
    if (sessionId) localStorage.setItem(sessionKey, sessionId);
    else localStorage.removeItem(sessionKey);
  } catch {
    // Reuse the session in this tab when the browser blocks local storage.
  }
}
