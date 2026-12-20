import { type FormEvent, useEffect, useState } from "react";
import { ApiError, askAssistant, decideAssistantAction, getAssistantPlan } from "./api";
import type { AssistantReply, PlanItem, Profession, Proposal } from "./api";

const sessionKey = "career.assistant.session";
const example = "Мне нравится работать руками.";
const toolStatus = { ok: "Готово", error: "Ошибка", pending: "Ждёт подтверждения" };
const planStatus = { want_to_try: "Хочу попробовать", done: "Пройдено" };

interface Turn {
  question: string | null;
  reply: AssistantReply;
}

function readSession() {
  try {
    return localStorage.getItem(sessionKey);
  } catch {
    return null;
  }
}

function storeSession(sessionId: string | null) {
  try {
    if (sessionId) localStorage.setItem(sessionKey, sessionId);
    else localStorage.removeItem(sessionKey);
  } catch {
    // Continue in the current tab when the browser blocks local storage.
  }
}

function isExpired(error: unknown) {
  return error instanceof ApiError && (error.status === 404 || error.status === 410);
}

function TurnReply({ turn, professions }: { turn: Turn; professions: Profession[] }) {
  const { reply } = turn;
  const targets = reply.profession_ids.flatMap((id) => professions.filter((item) => item.id === id));
  return (
    <li className="assistant-turn">
      {turn.question && <p className="assistant-question">{turn.question}</p>}
      <div className={`feedback-panel assistant-message${reply.kind === "tool_error" ? " feedback-error" : ""}`}>
        <p className="assistant-reply">{reply.message}</p>
        {!!targets.length && (
          <ul className="answer-links">
            {targets.map((profession) => (
              <li key={profession.id}><a href={`#profession-${profession.id}`}>{profession.name}</a></li>
            ))}
          </ul>
        )}
        {!!reply.sources.length && (
          <div className="assistant-sources">
            <h3>Источники</h3>
            {reply.sources.map((source) => (
              <blockquote key={source.id}>
                <cite>{source.title}</cite>
                <p>{source.excerpt}</p>
              </blockquote>
            ))}
          </div>
        )}
        {!!reply.trace.length && (
          <details className="assistant-trace">
            <summary>Как помощник ответил</summary>
            <ol aria-label="Вызовы инструментов">
              {reply.trace.map((item, index) => (
                <li key={index}><code>{item.tool}</code>{" "}<span>{toolStatus[item.status]}</span></li>
              ))}
            </ol>
          </details>
        )}
      </div>
    </li>
  );
}

export default function CareerAssistant({ professions }: { professions: Profession[] }) {
  const [initialSession] = useState(readSession);
  const [sessionId, setSessionId] = useState(initialSession);
  const [turns, setTurns] = useState<Turn[]>([]);
  const [proposal, setProposal] = useState<Proposal | null>(null);
  const [plan, setPlan] = useState<PlanItem[]>([]);
  const [question, setQuestion] = useState("");
  const [busy, setBusy] = useState<"question" | "action" | null>(null);
  const [questionError, setQuestionError] = useState("");
  const [actionError, setActionError] = useState("");
  const [restoring, setRestoring] = useState(Boolean(initialSession));
  const [restoreError, setRestoreError] = useState(false);
  const [restoreAttempt, setRestoreAttempt] = useState(0);

  useEffect(() => {
    if (!initialSession) return;
    const controller = new AbortController();
    getAssistantPlan(initialSession, controller.signal).then(({ plan: savedPlan }) => {
      if (!controller.signal.aborted) setPlan(savedPlan);
    }).catch((error: unknown) => {
      if (controller.signal.aborted) return;
      if (isExpired(error)) {
        setSessionId(null);
        storeSession(null);
      } else {
        setRestoreError(true);
      }
    }).finally(() => {
      if (!controller.signal.aborted) setRestoring(false);
    });
    return () => controller.abort();
  }, [initialSession, restoreAttempt]);

  function applyReply(reply: AssistantReply, submitted: string | null) {
    setSessionId(reply.session_id);
    storeSession(reply.session_id);
    setTurns((previous) => [...previous, { question: submitted, reply }]);
    setProposal(reply.proposal);
    setPlan(reply.plan);
    setRestoreError(false);
  }

  async function recommend(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const submitted = question.trim();
    if (!submitted || busy || restoring) return;
    setBusy("question");
    setQuestionError("");
    setActionError("");
    try {
      let reply;
      try {
        reply = await askAssistant(submitted, sessionId);
      } catch (error) {
        if (!sessionId || !isExpired(error)) throw error;
        setSessionId(null);
        storeSession(null);
        setTurns([]);
        setProposal(null);
        setPlan([]);
        reply = await askAssistant(submitted, null);
      }
      applyReply(reply, submitted);
      setQuestion("");
    } catch (error) {
      setQuestionError(error instanceof Error ? error.message : "Не удалось получить подсказку.");
    } finally {
      setBusy(null);
    }
  }

  async function decide(decision: "confirm" | "cancel") {
    if (!proposal || !sessionId || busy || restoring) return;
    setActionError("");
    setBusy("action");
    try {
      applyReply(await decideAssistantAction(proposal.id, sessionId, decision), null);
    } catch (error) {
      if (isExpired(error)) {
        setProposal(null);
        setActionError("Предложение устарело. Спроси помощника ещё раз.");
      } else if (error instanceof ApiError && error.status === 409) {
        setProposal(null);
        setActionError(error.message);
      } else {
        setActionError(error instanceof Error ? error.message : "Не удалось отправить решение.");
      }
    } finally {
      setBusy(null);
    }
  }

  const disabled = Boolean(busy) || restoring;

  return (
    <section className="assistant" id="assistant" aria-labelledby="assistant-title">
      <div className="assistant-copy">
        <h2 id="assistant-title">Что мне<br className="assistant-break" /> подойдёт?</h2>
        <p>Расскажи, что тебе интересно. Вместе найдём профессию и выберем, с чего начать.</p>
      </div>
      <div className="assistant-panel">
        <form onSubmit={recommend}>
          <label htmlFor="interest">Что тебе нравится делать?</label>
          <textarea
            id="interest"
            value={question}
            required
            maxLength={400}
            disabled={disabled}
            rows={3}
            placeholder="Например, люблю искать ошибки и работать по чертежу"
            onChange={(event) => {
              setQuestion(event.target.value);
              setQuestionError("");
            }}
          />
          <div className="form-actions">
            <button className="button button-accent" type="submit" disabled={disabled || !question.trim()}>
              {questionError ? "Повторить запрос" : "Получить подсказку"}
              <span aria-hidden="true">↗</span>
            </button>
            <button className="example-button" type="button" disabled={disabled} onClick={() => {
              setQuestion(example);
              setQuestionError("");
            }}>
              Подставить пример
            </button>
          </div>
        </form>
        {busy === "question" && <p role="status" className="feedback-panel">Помощник отвечает…</p>}
        {questionError && <p role="alert" className="feedback-panel feedback-error">{questionError}</p>}
        {!!turns.length && (
          <ol className="assistant-dialogue" aria-label="Диалог с помощником" aria-live="polite">
            {turns.map((turn, index) => <TurnReply key={index} turn={turn} professions={professions} />)}
          </ol>
        )}
        {proposal && (
          <div className="feedback-panel route-proposal" role="group" aria-label="Подтверждение маршрута">
            <p>{proposal.title}</p>
            <div className="form-actions">
              <button className="button button-accent" type="button" disabled={disabled} onClick={() => decide("confirm")}>
                {proposal.operation === "save" ? "Сохранить маршрут" : "Обновить маршрут"}
              </button>
              <button className="button button-outline" type="button" disabled={disabled} onClick={() => decide("cancel")}>
                Отменить
              </button>
            </div>
          </div>
        )}
        {busy === "action" && <p role="status" className="feedback-panel">Отправляем решение…</p>}
        {actionError && <p role="alert" className="feedback-panel feedback-error">{actionError}</p>}
        <section id="career-plan" className="feedback-panel career-plan" aria-labelledby="career-plan-title">
          <h3 id="career-plan-title">Мой маршрут</h3>
          {restoring ? (
            <p role="status">Загружаем маршрут…</p>
          ) : restoreError ? (
            <>
              <p role="alert">Не удалось загрузить маршрут.</p>
              <button className="button button-outline" type="button" disabled={disabled} onClick={() => {
                setRestoreError(false);
                setRestoring(true);
                setRestoreAttempt(restoreAttempt + 1);
              }}>
                Повторить загрузку маршрута
              </button>
            </>
          ) : plan.length ? (
            <ul className="plan-items">
              {plan.map((item) => (
                <li key={item.profession_id}>
                  <a href={`#profession-${item.profession_id}`}>{item.title}</a>
                  <span>{planStatus[item.status]}</span>
                </li>
              ))}
            </ul>
          ) : (
            <p>Маршрут пока пуст.</p>
          )}
        </section>
      </div>
    </section>
  );
}
