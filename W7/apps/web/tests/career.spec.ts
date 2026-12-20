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

test("Дан интерес, когда отправляю его, появляется ответ API со ссылкой на профессию", async ({ page }) => {
  await catalogOn(page);
  const question = "Мне нравится замечать маленькие ошибки";
  let finishRequest!: () => void;
  const waitForConfirmation = new Promise<void>((resolve) => {
    finishRequest = resolve;
  });
  await page.route("**/api/v1/recommendations", async (route) => {
    expect(route.request().postDataJSON()).toEqual({ question });
    await waitForConfirmation;
    await route.fulfill({
      json: { answer: "Посмотри, как проверяют размеры деталей.", profession_ids: ["quality"], mode: "ai" },
    });
  });

  await page.goto("/");
  const input = page.getByLabel("Что тебе нравится делать?");
  await expect(input).toHaveAttribute("maxlength", "400");
  await input.fill(question);
  await page.getByRole("button", { name: "Получить подсказку" }).click();
  try {
    await expect(page.getByRole("status")).toHaveText("Подбираем профессии…");
  } finally {
    finishRequest();
  }
  await expect(page.getByText("Посмотри, как проверяют размеры деталей.")).toBeVisible();
  await expect(page.getByText("ИИ", { exact: true })).toBeVisible();
  await expect(page.getByRole("link", { name: profession.name })).toHaveAttribute("href", "#profession-quality");
});

test("Дан сетевой сбой, когда повторяю запрос, интерес сохраняется", async ({ page }) => {
  await catalogOn(page);
  let attempts = 0;
  await page.route("**/api/v1/recommendations", (route) => {
    attempts += 1;
    if (attempts === 1) return route.abort("failed");
    return route.fulfill({
      json: { answer: "Попробуй работу контролёра.", profession_ids: ["quality"], mode: "demo" },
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
  await expect(page.getByText("Демо-режим")).toBeVisible();
  expect(attempts).toBe(2);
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

  await page.goto("/");
  await expect(page.getByRole("alert")).toHaveText(/каталог/i);
  await page.getByRole("button", { name: "Загрузить каталог снова" }).click();
  await expect(page.getByRole("article")).toHaveCount(5);
  expect(await page.evaluate(() => document.documentElement.scrollWidth)).toBe(390);
});
