import { expect, test, type Page } from "@playwright/test";

const quality = {
  id: "quality",
  name: "Контролёр качества",
  tagline: "Проверка деталей",
  description: "Контролёр сверяет детали с заданием.",
  activities: ["Сравнивает размеры"],
  interests: ["Люблю искать расхождения"],
  question: "Как проходит проверка?",
  trial: {
    prompt: "Как поступить с деталью, которая не совпала с чертежом?",
    options: ["Отметить для проверки", "Пропустить"],
    correct_index: 0,
    explanation: "Расхождение важно зафиксировать.",
  },
};

const accountant = { ...quality, id: "accounting", name: "Бухгалтер" };
const periods = [
  { title: "Начало смены", detail: "Контролёр сверяет задание с чертежом." },
  { title: "В течение дня", detail: "Проверяет партии и отмечает расхождения." },
  { title: "Конец смены", detail: "Передаёт коллегам результаты проверки." },
];
const sessionId = "workshop-demo-session";
const overview = {
  profession_id: quality.id,
  session_id: sessionId,
  mode: "ai",
  periods,
  message: "Так может выглядеть обычный день контролёра качества.",
};
const seedQuestion = "С кем работает контролёр?";

test.beforeEach(async ({ page }) => {
  await page.route("**/api/v1/professions", (route) => route.fulfill({
    json: { order: { title: "Учебный заказ", summary: "Проверяем партию деталей." }, professions: [quality, accountant] },
  }));
  await page.route("**/api/v1/assistant/plan", (route) => route.fulfill({ json: { plan: [] } }));
});

function choose(page: Page, profession: string) {
  const card = page.getByRole("article").filter({ has: page.getByRole("heading", { name: profession }) });
  return card.getByRole("button", { name: "Узнать, как проходит день" }).click();
}

test("Дан каталог, когда выбираю профессию, получаю три части рабочего дня и продолжаю разговор", async ({ page }) => {
  await page.addInitScript((id) => window.localStorage.setItem("career.assistant.session", id), sessionId);
  let requests = 0;
  await page.route("**/api/v1/workday", (route) => {
    const payload = route.request().postDataJSON();
    expect(payload.profession_id).toBe(quality.id);
    expect(payload.session_id).toBe(sessionId);
    if (++requests === 1) {
      expect(payload.question).toBeNull();
      expect(payload.history).toEqual([]);
      return route.fulfill({ json: overview });
    }
    expect(payload.question).toBe(seedQuestion);
    expect(payload.history).toEqual([{ role: "assistant", content: expect.stringContaining(periods[1].detail) }]);
    return route.fulfill({ json: { ...overview, periods: [], message: "Контролёр обсуждает расхождения с мастером участка." } });
  });

  await page.goto("/");
  await expect(page.getByRole("heading", { name: quality.name })).toBeVisible();
  expect(requests).toBe(0);
  await choose(page, quality.name);

  for (const period of periods) {
    await expect(page.getByRole("heading", { name: period.title, exact: true })).toBeVisible();
    await expect(page.getByText(period.detail, { exact: true })).toBeVisible();
  }
  await page.getByLabel("Что ещё узнать о рабочем дне?").fill(seedQuestion);
  await page.getByRole("button", { name: "Отправить вопрос" }).click();

  await expect(page.getByText("Контролёр обсуждает расхождения с мастером участка.", { exact: true })).toBeVisible();
  await expect(page.getByText(periods[0].detail, { exact: true })).toBeVisible();
  expect(requests).toBe(2);
});

test("Дан запрос первой профессии, когда выбираю другую, запоздавший ответ не попадает в новый диалог", async ({ page }) => {
  let respond!: () => void;
  let announce!: () => void;
  const held = new Promise<void>((resolve) => { respond = resolve; });
  const started = new Promise<void>((resolve) => { announce = resolve; });
  await page.route("**/api/v1/workday", async (route) => {
    const payload = route.request().postDataJSON();
    expect(payload.question).toBeNull();
    expect(payload.history).toEqual([]);
    if (payload.profession_id === quality.id) {
      announce();
      await held;
      await route.fulfill({ json: overview }).catch(() => undefined);
      return;
    }
    expect(payload.profession_id).toBe(accountant.id);
    const accountingDay = periods.map((period) => ({ ...period, detail: "Бухгалтер проверяет документы." }));
    await route.fulfill({ json: { ...overview, profession_id: accountant.id, periods: accountingDay, message: "" } });
  });

  await page.goto("/");
  await choose(page, quality.name);
  await started;
  try {
    await expect(page.getByRole("status").getByText("Загружаем рабочий день…")).toBeVisible();
    await choose(page, accountant.name);
    await expect(page.getByText("Бухгалтер проверяет документы.").first()).toBeVisible();
  } finally {
    respond();
  }
  await expect(page.getByText(periods[0].detail, { exact: true })).toHaveCount(0);
});

test("При потере соединения повторяю запрос и читаю справочный маршрут", async ({ page }) => {
  let requests = 0;
  await page.route("**/api/v1/workday", (route) => {
    if (++requests === 1) return route.abort("failed");
    return route.fulfill({ json: { ...overview, mode: "guide" } });
  });
  await page.goto("/");
  await choose(page, quality.name);

  await expect(page.getByRole("alert").getByText("Не удалось связаться с сервером. Попробуй ещё раз.")).toBeVisible();
  await page.getByRole("button", { name: "Повторить запрос" }).click();
  await expect(page.getByText("Обзор из справочника", { exact: true })).toBeVisible();
  await expect(page.getByRole("heading", { name: "Начало смены", exact: true })).toBeVisible();
});

test("Когда сессия истекла во время уточнения, начинаю обзор заново только явным действием", async ({ page }) => {
  let requests = 0;
  await page.route("**/api/v1/workday", (route) => {
    const payload = route.request().postDataJSON();
    if (++requests === 2) {
      expect(payload.question).toBe(seedQuestion);
      expect(payload.session_id).toBe(sessionId);
      return route.fulfill({ status: 404, json: { detail: "Сессия помощника не найдена." } });
    }
    expect(payload.question).toBeNull();
    expect(payload.session_id).toBeNull();
    expect(payload.history).toEqual([]);
    return route.fulfill({ json: { ...overview, session_id: requests === 1 ? sessionId : "new-session" } });
  });
  await page.goto("/");
  await choose(page, quality.name);
  await page.getByLabel("Что ещё узнать о рабочем дне?").fill(seedQuestion);
  await page.getByRole("button", { name: "Отправить вопрос" }).click();

  await expect(page.getByRole("alert").getByText("Сессия завершилась. Начни обзор заново, чтобы продолжить разговор.")).toBeVisible();
  await expect(page.getByRole("button", { name: "Отправить вопрос" })).toBeDisabled();
  expect(requests).toBe(2);

  await page.getByRole("button", { name: "Начать обзор заново" }).click();
  await expect(page.getByRole("heading", { name: "Начало смены", exact: true })).toBeVisible();
  await expect(page.getByLabel("Что ещё узнать о рабочем дне?")).toBeEmpty();
  expect(requests).toBe(3);
});

test("Когда модель недоступна во время уточнения, вижу конкретные этапы из справочника", async ({ page }) => {
  const guideText = "Уточнение недоступно. Вот справка о профессии.";
  const fallbackPeriods = [{ title: "Перед работой", detail: "Проверь задание на контроль партии." }];
  await page.route("**/api/v1/workday", (route) => {
    const payload = route.request().postDataJSON();
    if (payload.question === null) return route.fulfill({ json: overview });
    return route.fulfill({ json: { ...overview, mode: "guide", periods: fallbackPeriods, message: guideText } });
  });

  await page.goto("/");
  await choose(page, quality.name);
  await page.getByLabel("Что ещё узнать о рабочем дне?").fill(seedQuestion);
  await page.getByRole("button", { name: "Отправить вопрос" }).click();
  await expect(page.getByText(guideText, { exact: true })).toBeVisible();
  await expect(page.getByText(fallbackPeriods[0].detail, { exact: true })).toBeVisible();
  await expect(page.getByText(periods[0].detail, { exact: true })).toBeVisible();
});
