import { expect, test, type Page } from "@playwright/test";

const profession = {
  id: "quality",
  name: "Контролёр качества",
  tagline: "Проверь детали перед отгрузкой",
  description: "Контролёр сверяет партии с заданием.",
  activities: ["Сравнивает размеры"],
  interests: ["Люблю искать ошибки"],
  question: "Как проходит смена контролёра?",
  trial: {
    prompt: "Две подставки не совпали с образцом. Что сделать?",
    options: ["Отложить и отметить их", "Положить обратно в партию"],
    correct_index: 0,
    explanation: "Такие детали нужно отделить до повторной проверки.",
  },
};

const professions = {
  order: {
    title: "Партия из 24 подставок",
    summary: "Одна партия деталей для учебной мастерской.",
  },
  professions: [
    profession,
    { ...profession, id: "cnc", name: "Оператор станка с ЧПУ" },
    { ...profession, id: "welder", name: "Сварщик" },
    { ...profession, id: "warehouse", name: "Складской специалист" },
    { ...profession, id: "accounting", name: "Бухгалтер" },
  ],
};

async function catalogOn(page: Page) {
  await page.route("**/api/v1/professions", (route) => route.fulfill({ json: professions }));
}

test.beforeEach(async ({ page }) => {
  await page.route("**/api/v1/recommendations", (route) => route.fulfill({ status: 410 }));
});

const sessionId = "session-demo-487";
const savedRoute = { profession_id: "quality", title: "Проба контролёра качества", status: "want_to_try" };
const basicReply = {
  session_id: sessionId,
  kind: "answer",
  message: "Попробуй проверить размеры детали.",
  profession_ids: ["quality"],
  sources: [],
  trace: [],
  proposal: null,
  plan: [],
};
const proposal = { id: "review-72", operation: "save", title: savedRoute.title, profession_id: "quality" };
const proposalReply = {
  ...basicReply,
  kind: "confirmation",
  message: "Могу добавить пробу контролёра качества в твой маршрут.",
  proposal,
  sources: [
    {
      id: "quality-check",
      title: "Интервью о контроле качества",
      excerpt: "Подставку измеряют и сверяют с чертежом.",
    },
  ],
  trace: [
    { tool: "find_professions", status: "ok" },
    { tool: "search_sources", status: "ok" },
    { tool: "save_route", status: "pending" },
  ],
};

async function ask(page: Page, question: string) {
  await page.getByLabel("Что тебе нравится делать?").fill(question);
  await page.getByRole("button", { name: "Получить подсказку" }).click();
}

test("Дан каталог, когда открываю пробу профессии, вижу действие и объяснение", async ({ page }) => {
  await catalogOn(page);
  await page.goto("/");

  await expect(page.getByRole("heading", { name: "Попробуй профессию" })).toBeVisible();
  await expect(page.getByText("Партия из 24 подставок")).toBeVisible();
  await expect(page.getByRole("article")).toHaveCount(5);

  const card = page.getByRole("article").filter({ hasText: profession.name });
  const trialButton = card.getByRole("button", { name: "Открыть пробу" });
  await trialButton.click();
  await expect(card.getByText(profession.trial.prompt)).toBeVisible();
  await card.getByRole("button", { name: profession.trial.options[0] }).click();
  await expect(card.getByText("Верно")).toBeVisible();
  await expect(card.getByText(profession.trial.explanation)).toBeVisible();
});

test("Дан общий интерес, когда уточняю его, вижу диалог, источник и два вызова по порядку", async ({ page }) => {
  await catalogOn(page);
  const question = "Мне нравится работать руками";
  const detail = "Проверять размеры по чертежу";
  const clarification = "Тебе интереснее собирать детали или проверять размеры?";
  let calls = 0;
  let finishRequest!: () => void;
  const holdResponse = new Promise<void>((resolve) => {
    finishRequest = resolve;
  });
  await page.route("**/api/v1/assistant", async (route) => {
    if (++calls === 1) {
      expect(route.request().postDataJSON()).toEqual({ question });
      await holdResponse;
      return route.fulfill({
        json: { ...basicReply, kind: "clarification", message: clarification, profession_ids: [] },
      });
    }
    expect(route.request().postDataJSON()).toEqual({ question: detail, session_id: sessionId });
    return route.fulfill({ json: proposalReply });
  });

  await page.goto("/");
  const input = page.getByLabel("Что тебе нравится делать?");
  await expect(input).toHaveAttribute("maxlength", "400");
  await ask(page, question);
  try {
    await expect(page.getByRole("status")).toContainText("Помощник отвечает");
  } finally {
    finishRequest();
  }
  await expect(page.getByText(clarification)).toBeVisible();
  await expect(page.getByRole("button", { name: "Сохранить маршрут" })).toHaveCount(0);
  await ask(page, detail);
  await expect(page.getByText(clarification)).toBeVisible();
  await expect(page.getByText(detail, { exact: true })).toBeVisible();
  await expect(page.getByText("Интервью о контроле качества")).toBeVisible();
  await expect(page.getByText("Подставку измеряют и сверяют с чертежом.")).toBeVisible();
  await expect(page.getByRole("link", { name: profession.name })).toHaveAttribute("href", "#profession-quality");
  await page.getByText("Как помощник ответил", { exact: true }).click();
  await expect(page.getByRole("list", { name: "Вызовы инструментов" }).getByRole("listitem")).toHaveText([
    "find_professions Готово",
    "search_sources Готово",
    "save_route Ждёт подтверждения",
  ]);
  expect(calls).toBe(2);
});

test("Дано предложение, когда подтверждаю сохранение, маршрут восстанавливается после перезагрузки", async ({ page }) => {
  await catalogOn(page);
  let writes = 0;
  await page.route("**/api/v1/assistant", (route) => route.fulfill({ json: proposalReply }));
  await page.route("**/api/v1/assistant/actions/review-72", (route) => {
    expect(route.request().postDataJSON()).toEqual({ session_id: sessionId, decision: "confirm" });
    writes += 1;
    return route.fulfill({ json: { ...basicReply, message: "Маршрут сохранён.", plan: [savedRoute] } });
  });
  await page.route("**/api/v1/assistant/plan", (route) => {
    expect(route.request().headers()["x-career-session"]).toBe(sessionId);
    return route.fulfill({ json: { plan: writes ? [savedRoute] : [] } });
  });

  await page.goto("/");
  await ask(page, "Сохрани пробу контролёра");
  const plan = page.getByRole("region", { name: "Мой маршрут" });
  const confirm = page.getByRole("button", { name: "Сохранить маршрут" });
  await expect(confirm).toBeVisible();
  await expect(plan.getByText(savedRoute.title)).toHaveCount(0);
  expect(writes).toBe(0);
  await confirm.click();
  await expect(plan.getByRole("link", { name: savedRoute.title })).toBeVisible();
  await page.reload();
  await expect(plan.getByRole("link", { name: savedRoute.title })).toBeVisible();
  await expect(plan.getByText("Хочу попробовать")).toBeVisible();
  expect(writes).toBe(1);
});

test("Дано предложение обновить маршрут, когда отменяю, текущий шаг остаётся в плане", async ({ page }) => {
  await catalogOn(page);
  await page.route("**/api/v1/assistant", (route) => route.fulfill({
    json: {
      ...proposalReply,
      proposal: { ...proposal, operation: "update" },
      plan: [savedRoute],
    },
  }));
  await page.route("**/api/v1/assistant/actions/review-72", (route) => {
    expect(route.request().postDataJSON()).toEqual({ session_id: sessionId, decision: "cancel" });
    return route.fulfill({ json: { ...basicReply, message: "Предложение отменено.", plan: [savedRoute] } });
  });
  await page.goto("/");
  await ask(page, "Отметь пробу контролёра как пройденную");
  await expect(page.getByRole("button", { name: "Обновить маршрут" })).toBeVisible();
  await page.getByRole("button", { name: "Отменить", exact: true }).click();
  await expect(page.getByText("Предложение отменено.")).toBeVisible();
  await expect(page.getByRole("button", { name: "Обновить маршрут" })).toHaveCount(0);
  await expect(page.getByRole("region", { name: "Мой маршрут" }).getByText("Хочу попробовать")).toBeVisible();
});

test("Дана ошибка подтверждения, когда пытаюсь сохранить, вижу причину и могу повторить вручную", async ({ page }) => {
  await catalogOn(page);
  await page.route("**/api/v1/assistant", (route) => route.fulfill({ json: proposalReply }));
  await page.route("**/api/v1/assistant/actions/review-72", (route) => route.fulfill({
    status: 503,
    json: { detail: "Сейчас сохранить маршрут не получилось. Попробуй ещё раз." },
  }));
  await page.goto("/");
  await ask(page, "Добавь контролёра в маршрут");
  const confirm = page.getByRole("button", { name: "Сохранить маршрут" });
  await confirm.click();
  await expect(page.getByRole("alert")).toContainText("сохранить маршрут не получилось");
  await expect(confirm).toBeEnabled();
  await expect(page.getByRole("region", { name: "Мой маршрут" }).getByText(savedRoute.title)).toHaveCount(0);
  await expect(page.getByText("Маршрут сохранён.", { exact: true })).toHaveCount(0);
});

test("Дан отказ инструмента, когда помощник отвечает, видна причина без предложения записи", async ({ page }) => {
  await catalogOn(page);
  await page.route("**/api/v1/assistant", (route) => route.fulfill({
    json: {
      ...basicReply,
      kind: "tool_error",
      message: "Не удалось открыть источник. Можно начать с карточки профессии.",
      trace: [{ tool: "search_sources", status: "error" }],
    },
  }));
  await page.goto("/");
  await ask(page, "Найди интервью контролёра");
  await expect(page.getByText("Не удалось открыть источник. Можно начать с карточки профессии.")).toBeVisible();
  await page.getByText("Как помощник ответил", { exact: true }).click();
  await expect(page.getByRole("list", { name: "Вызовы инструментов" })).toContainText("Ошибка");
  await expect(page.getByRole("button", { name: "Сохранить маршрут" })).toHaveCount(0);
});

test("Дан сетевой сбой, когда повторяю запрос, интерес сохраняется", async ({ page }) => {
  await catalogOn(page);
  let attempts = 0;
  await page.route("**/api/v1/assistant", (route) => {
    attempts += 1;
    if (attempts === 1) return route.abort("failed");
    return route.fulfill({
      json: { ...basicReply, message: "Попробуй работу контролёра." },
    });
  });

  await page.goto("/");
  const input = page.getByLabel("Что тебе нравится делать?");
  await input.fill("Мне нравится проверять, всё ли точно");
  await page.getByRole("button", { name: "Получить подсказку" }).click();
  await expect(page.getByRole("alert")).toHaveText(/не удалось связаться/i);
  await expect(input).toHaveValue("Мне нравится проверять, всё ли точно");
  await page.getByRole("button", { name: "Повторить запрос" }).click();
  await expect(page.getByText("Попробуй работу контролёра.")).toBeVisible();
  expect(attempts).toBe(2);
});

test("Дана устаревшая анонимная сессия, когда возвращаюсь, новый вопрос начинается без прежнего ID", async ({ page }) => {
  await catalogOn(page);
  let requests = 0;
  await page.route("**/api/v1/assistant", (route) => {
    expect(route.request().postDataJSON()).toEqual({ question: "Подбери пробу" });
    requests += 1;
    return route.fulfill({ json: { ...basicReply, session_id: requests === 1 ? "old-session" : sessionId } });
  });
  await page.route("**/api/v1/assistant/plan", (route) => {
    expect(route.request().headers()["x-career-session"]).toBe("old-session");
    return route.fulfill({ status: 404, json: { detail: "Сессия не найдена." } });
  });

  await page.goto("/");
  await ask(page, "Подбери пробу");
  await expect(page.getByText(basicReply.message)).toBeVisible();
  await page.reload();
  await ask(page, "Подбери пробу");
  await expect(page.getByText(basicReply.message)).toBeVisible();
  expect(requests).toBe(2);
});

test("Дан телефон, когда каталог отвечает ошибкой, повтор загружает карточки без горизонтальной прокрутки", async ({
  page,
}) => {
  await page.setViewportSize({ width: 390, height: 844 });
  let attempts = 0;
  await page.route("**/api/v1/professions", (route) => {
    attempts += 1;
    if (attempts === 1) return route.fulfill({ status: 503 });
    return route.fulfill({ json: professions });
  });
  await page.route("**/api/v1/assistant", (route) => route.fulfill({ json: proposalReply }));

  await page.goto("/");
  await expect(page.getByRole("alert")).toHaveText(/каталог/i);
  await page.getByRole("button", { name: "Загрузить каталог снова" }).click();
  await expect(page.getByRole("article")).toHaveCount(5);
  await ask(page, "Что можно попробовать?");
  await expect(page.getByRole("button", { name: "Сохранить маршрут" })).toBeVisible();
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(390);
});
