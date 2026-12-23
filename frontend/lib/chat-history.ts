export type ConversationSurface = "chat" | "search" | "analyze";

export interface StoredMessage {
  id: string;
  role: "user" | "assistant";
  content: string;
  timestamp: string;
  modelUsed?: string;
  // Part of the conversation and sent to the model, but not drawn in the
  // transcript; see Message in components/ChatBox.tsx.
  hidden?: boolean;
}

export interface Conversation {
  id: string;
  surface: ConversationSurface;
  contextId?: string;
  title: string;
  messages: StoredMessage[];
  createdAt: string;
  updatedAt: string;
}

const STORAGE_KEY_PREFIX = "vcell-ai-chat-history";

const getStorageKey = (userSub: string): string =>
  `${STORAGE_KEY_PREFIX}:${userSub}`;

export const generateId = (): string => {
  if (typeof crypto !== "undefined" && "randomUUID" in crypto) {
    return crypto.randomUUID();
  }
  return `${Date.now()}-${Math.random().toString(36).slice(2)}`;
};

export const loadConversations = (userSub: string): Conversation[] => {
  if (typeof window === "undefined") return [];
  try {
    const raw = window.localStorage.getItem(getStorageKey(userSub));
    if (!raw) return [];
    const parsed = JSON.parse(raw);
    return Array.isArray(parsed) ? parsed : [];
  } catch {
    return [];
  }
};

export const persistConversations = (
  userSub: string,
  conversations: Conversation[],
): void => {
  if (typeof window === "undefined") return;
  try {
    window.localStorage.setItem(
      getStorageKey(userSub),
      JSON.stringify(conversations),
    );
  } catch {
    // Ignore storage write failures (e.g. quota exceeded, private browsing).
  }
};

export const buildConversation = (params: {
  surface: ConversationSurface;
  contextId?: string;
  title: string;
  messages: StoredMessage[];
}): Conversation => {
  const now = new Date().toISOString();
  return {
    id: generateId(),
    surface: params.surface,
    contextId: params.contextId,
    title: params.title,
    messages: params.messages,
    createdAt: now,
    updatedAt: now,
  };
};

export const appendMessage = (
  conversations: Conversation[],
  id: string,
  message: StoredMessage,
): Conversation[] =>
  conversations.map((conv) =>
    conv.id === id
      ? {
          ...conv,
          messages: [...conv.messages, message],
          updatedAt: new Date().toISOString(),
        }
      : conv,
  );

export const renameConversation = (
  conversations: Conversation[],
  id: string,
  title: string,
): Conversation[] =>
  conversations.map((conv) =>
    conv.id === id
      ? { ...conv, title, updatedAt: new Date().toISOString() }
      : conv,
  );

export const deleteConversation = (
  conversations: Conversation[],
  id: string,
): Conversation[] => conversations.filter((conv) => conv.id !== id);

// Makes the biomodel IDs in an assistant reply bold. The pattern also finds
// links, addresses, code and math, and they are returned unchanged: the stars
// would be visible in them, and an address with stars in it doesn't work.
export const formatBiomodelIds = (
  content: string,
  bmkeys: string[],
): string => {
  if (!bmkeys || bmkeys.length === 0) return content;

  const ids = new Set(bmkeys.map(String));
  const pattern =
    /\[[^\]]*\]\([^)]*\)|https?:\/\/\S+|\/\d+|`+[^`]+`+|\$+[^$]+\$+|\b\d+\b/g;

  return content.replace(pattern, (match) =>
    ids.has(match) ? `**${match}**` : match,
  );
};
