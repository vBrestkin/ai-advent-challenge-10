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

export interface Recommendation {
  answer: string;
  profession_ids: string[];
  mode: "ai" | "demo";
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
    throw new Error(errorMessage(body?.detail) || "Сервис временно недоступен. Попробуй ещё раз.");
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

export function getRecommendation(question: string) {
  return request<Recommendation>("recommendations", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ question }),
  });
}
