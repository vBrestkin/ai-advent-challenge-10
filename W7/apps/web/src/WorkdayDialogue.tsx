import { type FormEvent, useCallback, useEffect, useRef, useState } from "react";
import { ApiError, askWorkday, type Profession, type WorkdayMessage, type WorkdayReply } from "./api";
import { readAssistantSession, storeAssistantSession } from "./assistantSession";

const followUps = ["С кем работает специалист?", "Что бывает сложным в течение дня?"];
const expiredSession = {
  message: "Сессия завершилась. Начни обзор заново, чтобы продолжить разговор.",
  question: null,
  restart: true,
};

interface Turn {
  question: string;
  reply: WorkdayReply;
}

function workdayHistory(overview: WorkdayReply, turns: Turn[]): WorkdayMessage[] {
  const day = overview.periods.map(({ title, detail }) => `${title}. ${detail}`).join("\n");
  return [
    { role: "assistant" as const, content: [day, overview.message].filter(Boolean).join("\n") },
    ...turns.flatMap(({ question, reply }) => [
      { role: "user" as const, content: question },
      { role: "assistant" as const, content: reply.message },
    ]),
  ]
    .filter(({ content }) => content.trim())
    .slice(-6)
    .map(({ role, content }) => ({ role, content: content.slice(0, 1200) }));
}

export default function WorkdayDialogue({ profession, onClose }: { profession: Profession; onClose: () => void }) {
  const [overview, setOverview] = useState<WorkdayReply | null>(null);
  const [turns, setTurns] = useState<Turn[]>([]);
  const [question, setQuestion] = useState("");
  const [pending, setPending] = useState(true);
  const [error, setError] = useState<{ message: string; question: string | null; restart?: boolean } | null>(null);
  const heading = useRef<HTMLHeadingElement>(null);
  const active = useRef<AbortController | null>(null);

  const send = useCallback(async (submitted: string | null, history: WorkdayMessage[]) => {
    if (active.current) return;
    const sessionId = readAssistantSession();
    if (submitted !== null && !sessionId) {
      setError(expiredSession);
      return;
    }
    const controller = new AbortController();
    active.current = controller;
    setPending(true);
    setError(null);
    const request = (id: string | null) => askWorkday(profession.id, id, submitted, history, controller.signal);

    try {
      let reply: WorkdayReply;
      try {
        reply = await request(sessionId);
      } catch (failure) {
        if (controller.signal.aborted || !sessionId || !(failure instanceof ApiError)
          || ![404, 410].includes(failure.status)) throw failure;
        if (readAssistantSession() === sessionId) storeAssistantSession(null);
        const replacement = readAssistantSession();
        if (submitted !== null && !replacement) {
          setError(expiredSession);
          return;
        }
        reply = await request(replacement);
      }
      if (controller.signal.aborted) return;
      if (reply.profession_id !== profession.id) {
        throw new Error("Сервер прислал ответ для другой профессии. Попробуй ещё раз.");
      }
      storeAssistantSession(reply.session_id);
      if (submitted === null) {
        setOverview(reply);
      } else {
        setTurns((previous) => [...previous, { question: submitted, reply }]);
        setQuestion("");
      }
    } catch (failure) {
      if (!controller.signal.aborted) {
        setError({
          message: failure instanceof Error ? failure.message : "Не удалось рассказать о рабочем дне.",
          question: submitted,
        });
      }
    } finally {
      if (active.current === controller) {
        active.current = null;
        setPending(false);
      }
    }
  }, [profession.id]);

  useEffect(() => {
    heading.current?.focus();
    void send(null, []);
    return () => {
      active.current?.abort();
      active.current = null;
    };
  }, [send]);

  const canAsk = !pending && !error?.restart;

  function ask(submitted: string) {
    const trimmed = submitted.trim();
    if (!canAsk || !overview || !trimmed) return;
    void send(trimmed, workdayHistory(overview, turns));
  }

  function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    ask(question);
  }

  function retry() {
    if (!error) return;
    if (error.restart) {
      setOverview(null);
      setTurns([]);
      setQuestion("");
      void send(null, []);
      return;
    }
    void send(error.question, overview ? workdayHistory(overview, turns) : []);
  }

  return (
    <section className="workday" id="workday" aria-labelledby="workday-title">
      <div className="workday-heading">
        <div>
          <h2 id="workday-title" tabIndex={-1}>Обычный рабочий день <span>{profession.name}</span></h2>
          <p>Пример смены. Задачи и порядок работы могут различаться на разных предприятиях.</p>
        </div>
        <button className="workday-close" type="button" onClick={onClose}>Закрыть рабочий день</button>
      </div>

      {overview && (
        <>
          {overview.mode === "guide" && <p className="workday-guide">Обзор из справочника</p>}
          {!!overview.periods.length && (
            <ol className="workday-timeline" aria-label="Этапы рабочего дня">
              {overview.periods.map((period, index) => (
                <li key={index}>
                  <h3>{period.title}</h3>
                  <p>{period.detail}</p>
                </li>
              ))}
            </ol>
          )}
          {overview.message && <p className="workday-summary">{overview.message}</p>}

          {!!turns.length && (
            <ol className="workday-dialogue" aria-label="Мои вопросы о рабочем дне" aria-live="polite">
              {turns.map(({ question: asked, reply }, index) => (
                <li key={index}>
                  <p className="workday-question">{asked}</p>
                  <div className="workday-answer">
                    {reply.mode === "guide" && <p className="workday-guide">Ответ из справочника</p>}
                    <p>{reply.message}</p>
                    {reply.mode === "guide" && overview.mode !== "guide" && reply.periods.length > 0 && (
                      <dl className="workday-guide-periods">
                        {reply.periods.map((period, index) => (
                          <div key={index}>
                            <dt>{period.title}</dt>
                            <dd>{period.detail}</dd>
                          </div>
                        ))}
                      </dl>
                    )}
                  </div>
                </li>
              ))}
            </ol>
          )}

          <form className="workday-form" onSubmit={submit}>
            <label htmlFor="workday-question">Что ещё узнать о рабочем дне?</label>
            {!turns.length && (
              <div className="workday-prompts">
                {followUps.map((suggestion) => (
                  <button key={suggestion} type="button" disabled={!canAsk} onClick={() => ask(suggestion)}>
                    {suggestion}
                  </button>
                ))}
              </div>
            )}
            <textarea
              id="workday-question"
              rows={2}
              maxLength={400}
              disabled={!canAsk}
              value={question}
              onChange={(event) => setQuestion(event.target.value)}
            />
            <button className="button button-accent" type="submit" disabled={!canAsk || !question.trim()}>
              Отправить вопрос
            </button>
          </form>
        </>
      )}

      {pending && <p className="workday-feedback" role="status">{overview ? "Помощник отвечает…" : "Загружаем рабочий день…"}</p>}
      {error && (
        <div className="workday-feedback feedback-error" role="alert">
          <p>{error.message}</p>
          <button className="button button-outline" type="button" onClick={retry}>
            {error.restart ? "Начать обзор заново" : "Повторить запрос"}
          </button>
        </div>
      )}
    </section>
  );
}
