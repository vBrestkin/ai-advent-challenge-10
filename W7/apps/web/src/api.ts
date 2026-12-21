export interface Profession {
  id: string;
  name: string;
  tagline: string;
  description: string;
  activities: string[];
  interests: string[];
  question: string;
  trial: {
    prompt: string;
    options: string[];
    correct_index: number;
    explanation: string;
  };
}

export interface Catalog {
  order: { title: string; summary: string };
  professions: Profession[];
}

export interface PlanItem {
  profession_id: string;
  title: string;
  status: "want_to_try" | "done";
}

export interface Proposal {
  id: string;
  operation: "save" | "update";
  title: string;
  profession_id: string;
}

export interface AssistantReply {
  session_id: string;
  kind: "answer" | "clarification" | "confirmation" | "tool_error";
  message: string;
  profession_ids: string[];
  sources: { id: string; title: string; excerpt: string }[];
  trace: { tool: string; status: "ok" | "error" | "pending" }[];
  proposal: Proposal | null;
  plan: PlanItem[];
}

export interface WorkdayMessage {
  role: "user" | "assistant";
  content: string;
}

export interface WorkdayReply {
  session_id: string;
  profession_id: string;
  mode: "ai" | "guide";
  periods: { title: string; detail: string }[];
  message: string;
}

export class ApiError extends Error {
  constructor(message: string, readonly status: number) {
    super(message);
  }
}

function errorMessage(detail: unknown) {
  if (typeof detail === "string" && detail.trim()) return detail;
  if (detail && typeof detail === "object" && "message" in detail && typeof detail.message === "string") {
    return detail.message;
  }
  return null;
}

async function request<T>(path: string, options: RequestInit): Promise<T> {
  let response: Response;
  try {
    response = await fetch(`/api/v1/${path}`, {
      ...options,
      redirect: "error",
      signal: options.signal ?? AbortSignal.timeout(45_000),
    });
  } catch (error) {
    if (error instanceof DOMException && error.name === "TimeoutError") {
      throw new Error("Сервер отвечает слишком долго. Попробуй ещё раз.");
    }
    throw new Error("Не удалось связаться с сервером. Попробуй ещё раз.");
  }

  if (!response.ok) {
    const body = await response.json().catch(() => null);
    throw new ApiError(
      errorMessage(body?.detail) || "Сервис временно недоступен. Попробуй ещё раз.",
      response.status,
    );
  }

  try {
    return await response.json();
  } catch {
    throw new Error("Сервер прислал непонятный ответ. Попробуй ещё раз.");
  }
}

export function getCatalog(signal: AbortSignal) {
  return request<Catalog>("professions", { signal: AbortSignal.any([signal, AbortSignal.timeout(12_000)]) });
}

function postAssistant(path: string, data: object) {
  return request<AssistantReply>(path, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(data),
  });
}

export function askAssistant(question: string, sessionId: string | null) {
  return postAssistant("assistant", sessionId ? { question, session_id: sessionId } : { question });
}

export function decideAssistantAction(actionId: string, sessionId: string, decision: "confirm" | "cancel") {
  return postAssistant(`assistant/actions/${encodeURIComponent(actionId)}`, { session_id: sessionId, decision });
}

export function getAssistantPlan(sessionId: string, signal: AbortSignal) {
  return request<{ plan: PlanItem[] }>("assistant/plan", {
    headers: { "X-Career-Session": sessionId },
    signal: AbortSignal.any([signal, AbortSignal.timeout(12_000)]),
  });
}

export function askWorkday(
  professionId: string, sessionId: string | null, question: string | null, history: WorkdayMessage[], signal: AbortSignal,
) {
  return request<WorkdayReply>("workday", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ profession_id: professionId, session_id: sessionId, question, history }),
    signal: AbortSignal.any([signal, AbortSignal.timeout(45_000)]),
  });
}
