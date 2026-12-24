const LEGACY_STORAGE_KEY = "trainpilot.assistant.display-name";
const DEFAULT_NAME = "Axiom";
const DEFAULT_INITIALS = "AX";

try {
  localStorage.removeItem(LEGACY_STORAGE_KEY);
} catch { /* Ignore storage access errors. */ }

export function getAssistantName() { return DEFAULT_NAME; }
export function getAssistantInitials() { return DEFAULT_INITIALS; }

export function initAssistantIdentity() {
  document.querySelectorAll("[data-assistant-name]").forEach(node => { node.textContent = DEFAULT_NAME; });
  document.querySelectorAll("[data-assistant-initials]").forEach(node => { node.textContent = DEFAULT_INITIALS; });
}
