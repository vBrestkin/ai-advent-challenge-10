import { useEffect, useState } from "react";
import { getCatalog, type Catalog, type Profession } from "./api";
import CareerAssistant from "./CareerAssistant";
import WorkdayDialogue from "./WorkdayDialogue";

const professionMarks: Record<string, string> = {
  quality: "◎",
  cnc: "⊞",
  welder: "✦",
  warehouse: "▤",
  accounting: "≋",
};

function ProfessionCard({ profession, onWorkday, activeWorkday }: {
  profession: Profession;
  onWorkday: (profession: Profession) => void;
  activeWorkday: boolean;
}) {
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
      <button
        className="workday-explore"
        type="button"
        aria-expanded={activeWorkday}
        aria-controls={activeWorkday ? "workday" : undefined}
        onClick={() => onWorkday(profession)}
      >
        Узнать, как проходит день <span aria-hidden="true">↗</span>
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

export default function App() {
  const [catalog, setCatalog] = useState<Catalog | null>(null);
  const [catalogError, setCatalogError] = useState("");
  const [reload, setReload] = useState(0);
  const [workdayProfession, setWorkdayProfession] = useState<Profession | null>(null);

  function openWorkday(profession: Profession) {
    if (workdayProfession?.id === profession.id) {
      document.getElementById("workday-title")?.focus();
      return;
    }
    setWorkdayProfession(profession);
  }

  function closeWorkday() {
    const card = document.getElementById(`profession-${workdayProfession?.id}`);
    setWorkdayProfession(null);
    card?.querySelector<HTMLButtonElement>(".workday-explore")?.focus();
  }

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
              {catalog.professions.map((profession) => (
                <ProfessionCard
                  key={profession.id}
                  profession={profession}
                  activeWorkday={workdayProfession?.id === profession.id}
                  onWorkday={openWorkday}
                />
              ))}
            </div>
          ) : <p role="status" className="feedback-panel">Загружаем профессии…</p>}
        </section>

        {workdayProfession && (
          <WorkdayDialogue key={workdayProfession.id} profession={workdayProfession} onClose={closeWorkday} />
        )}

        <CareerAssistant professions={catalog?.professions ?? []} />
      </main>
      <footer className="shell site-footer">
        <span>Мастерская выбора</span>
        <a href="https://unsplash.com/photos/w7w4T9M0TXg">Фото цеха · Cemrecan Yurtman</a>
      </footer>
    </>
  );
}
