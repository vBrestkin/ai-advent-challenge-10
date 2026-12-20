import { type FormEvent, useEffect, useState } from "react";
import { getCatalog, getRecommendation, type Catalog, type Profession, type Recommendation } from "./api";

const professionMarks: Record<string, string> = {
  quality: "◎",
  cnc: "⊞",
  welder: "✦",
  warehouse: "▤",
  accounting: "≋",
};

const example = "Мне нравится проверять детали по чертежу и замечать расхождения.";

function ProfessionCard({ profession }: { profession: Profession }) {
  const [showTrial, setShowTrial] = useState(false);
  const [selected, setSelected] = useState<number | null>(null);
  const trialId = `trial-${profession.id}`;
  const correct = selected === profession.trial.correct_index;

  return (
    <article className="profession-card" id={`profession-${profession.id}`} data-profession={profession.id}>
      <div className="profession-mark" aria-hidden="true">{professionMarks[profession.id] ?? "◆"}</div>
      <h3>{profession.name}</h3>
      <p className="profession-tagline">{profession.tagline}</p>
      <p className="profession-description">{profession.description}</p>
      {!!profession.activities.length && (
        <ul className="activities">
          {profession.activities.map((activity) => <li key={activity}>{activity}</li>)}
        </ul>
      )}
      <button
        className="trial-toggle"
        type="button"
        aria-expanded={showTrial}
        aria-controls={trialId}
        onClick={() => setShowTrial(!showTrial)}
      >
        {showTrial ? "Свернуть пробу" : "Открыть пробу"} <span aria-hidden="true">{showTrial ? "−" : "↗"}</span>
      </button>
      {showTrial && (
        <fieldset id={trialId} className="trial">
          <legend>{profession.trial.prompt}</legend>
          {profession.trial.options.map((option, index) => (
            <button
              className="trial-option"
              key={option}
              type="button"
              aria-pressed={selected === index}
              onClick={() => setSelected(index)}
            >
              {option}
            </button>
          ))}
          {selected !== null && (
            <div className="trial-feedback" data-correct={correct} aria-live="polite">
              <strong>{correct ? "Верно" : "Попробуй ещё"}</strong>
              <p>{profession.trial.explanation}</p>
            </div>
          )}
        </fieldset>
      )}
    </article>
  );
}

function CareerAssistant({ professions }: { professions: Profession[] }) {
  const [question, setQuestion] = useState("");
  const [pending, setPending] = useState(false);
  const [answer, setAnswer] = useState<Recommendation | null>(null);
  const [error, setError] = useState("");

  async function recommend(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (!question.trim() || pending) return;
    setPending(true);
    setAnswer(null);
    setError("");
    try {
      setAnswer(await getRecommendation(question.trim()));
    } catch (failure) {
      setError(failure instanceof Error ? failure.message : "Не удалось получить подсказку.");
    } finally {
      setPending(false);
    }
  }

  const targets = answer?.profession_ids.flatMap((id) => {
    const profession = professions.find((item) => item.id === id);
    return profession ? [profession] : [];
  }) ?? [];

  return (
    <section className="assistant" id="assistant" aria-labelledby="assistant-title">
      <div className="assistant-copy">
        <h2 id="assistant-title">Что мне<br className="assistant-break" /> подойдёт?</h2>
        <p>Расскажи о том, что тебе нравится. Помощник предложит, с какой профессии начать.</p>
      </div>
      <div className="assistant-panel">
        <form onSubmit={recommend}>
          <label htmlFor="interest">Что тебе нравится делать?</label>
          <textarea
            id="interest"
            value={question}
            required
            maxLength={400}
            disabled={pending}
            rows={3}
            placeholder="Например, люблю искать ошибки и работать по чертежу"
            aria-describedby="interest-help"
            onChange={(event) => {
              setQuestion(event.target.value);
              setError("");
            }}
          />
          <p id="interest-help" className="form-hint">Достаточно пары фраз об интересах.</p>
          <div className="form-actions">
            <button className="button button-accent" type="submit" disabled={pending || !question.trim()}>
              {error ? "Повторить запрос" : "Получить подсказку"}
              <span aria-hidden="true">↗</span>
            </button>
            <button className="example-button" type="button" disabled={pending} onClick={() => {
              setQuestion(example);
              setError("");
            }}>
              Подставить пример
            </button>
          </div>
        </form>
        {pending && <p role="status" className="feedback-panel">Подбираем профессии…</p>}
        {error && <p role="alert" className="feedback-panel feedback-error">{error}</p>}
        {answer && (
          <div className="feedback-panel feedback-answer" aria-live="polite">
            <span className="answer-mode">{answer.mode === "ai" ? "ИИ" : "Демо-режим"}</span>
            <p>{answer.answer}</p>
            {!!targets.length && (
              <ul className="answer-links">
                {targets.map((profession) => (
                  <li key={profession.id}><a href={`#profession-${profession.id}`}>{profession.name}</a></li>
                ))}
              </ul>
            )}
          </div>
        )}
      </div>
    </section>
  );
}

export default function App() {
  const [catalog, setCatalog] = useState<Catalog | null>(null);
  const [catalogError, setCatalogError] = useState("");
  const [reload, setReload] = useState(0);

  useEffect(() => {
    const controller = new AbortController();
    getCatalog(controller.signal)
      .then(setCatalog)
      .catch(() => {
        if (!controller.signal.aborted) setCatalogError("Не удалось загрузить каталог профессий.");
      });
    return () => controller.abort();
  }, [reload]);

  return (
    <>
      <header className="site-header">
        <div className="shell header-content">
          <a className="brand" href="#top"><span aria-hidden="true">✷</span> Мастерская выбора</a>
          <nav aria-label="Разделы сайта">
            <a href="#catalog">Профессии</a>
            <a href="#assistant">Помощник</a>
          </nav>
        </div>
      </header>

      <main className="shell" id="top">
        <section className="hero" aria-labelledby="page-title">
          <div className="hero-copy">
            <h1 id="page-title">Попробуй<br /> профессию<span>.</span></h1>
            <p>Проследи, как делают партию деталей, и попробуй себя в одной из пяти ролей на производстве.</p>
            <div className="hero-actions">
              <a className="button button-accent" href="#catalog">Смотреть профессии <span aria-hidden="true">↓</span></a>
              <a className="hero-link" href="#assistant">Спросить помощника <span aria-hidden="true">↗</span></a>
            </div>
          </div>
          <figure className="hero-photo">
            <img
              src="/workshop.webp"
              alt="Специалист работает со станком для обработки металла"
              width={1400}
              height={788}
              fetchPriority="high"
            />
          </figure>
        </section>

        <section className="catalog" id="catalog" aria-labelledby="catalog-title">
          <div className="catalog-heading">
            <h2 id="catalog-title">Кто создаёт<br className="catalog-break" /> детали</h2>
            {catalog && (
              <div className="order">
                <h3>{catalog.order.title}</h3>
                <p>{catalog.order.summary}</p>
              </div>
            )}
          </div>
          {catalogError ? (
            <div className="feedback-panel">
              <p role="alert">{catalogError}</p>
              <button className="button button-outline" type="button" onClick={() => {
                setCatalogError("");
                setReload(reload + 1);
              }}>
                Загрузить каталог снова
              </button>
            </div>
          ) : catalog ? (
            <div className="career-grid">
              {catalog.professions.map((profession) => <ProfessionCard key={profession.id} profession={profession} />)}
            </div>
          ) : <p role="status" className="feedback-panel">Загружаем профессии…</p>}
        </section>

        <CareerAssistant professions={catalog?.professions ?? []} />
      </main>
      <footer className="shell site-footer">
        <span>Мастерская выбора</span>
        <a href="https://unsplash.com/photos/w7w4T9M0TXg">Фото цеха · Cemrecan Yurtman</a>
      </footer>
    </>
  );
}
