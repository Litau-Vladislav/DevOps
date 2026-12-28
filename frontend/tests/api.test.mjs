import assert from "node:assert/strict";
import { test } from "node:test";
import { runJob } from "../src/api.ts";

const API_URL = "http://127.0.0.1:8000";
const SOURCE_URL = "https://quotes.toscrape.com/scroll";
const JOB_ID = "test-job";
const JOB_URL = `${API_URL}/jobs/${JOB_ID}`;

function flushRequests() {
  return new Promise((resolve) => setImmediate(resolve));
}

test("ожидает ответ перед новым опросом и загружает результат один раз", async (t) => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const calls = [];
  const quotes = [{ text: "Тестовая цитата", author: "Автор", tags: ["тест"] }];
  let replyToFirstPoll;
  t.mock.method(globalThis, "fetch", (url, init) => {
    calls.push(url);
    if (url === `${API_URL}/jobs`) {
      assert.equal(init.method, "POST");
      assert.deepEqual(JSON.parse(init.body), { url: SOURCE_URL });
      return Response.json({ job_id: JOB_ID }, { status: 202 });
    }
    if (calls.length === 2) {
      return new Promise((resolve) => {
        replyToFirstPoll = resolve;
      });
    }
    if (url === JOB_URL) return Response.json({ job_id: JOB_ID, status: "done" });
    return Response.json(quotes);
  });

  const progress = [];
  const result = runJob(API_URL, SOURCE_URL, new AbortController().signal, (id, status) => {
    progress.push([id, status]);
  });

  await flushRequests();
  t.mock.timers.tick(2_999);
  assert.deepEqual(calls, [`${API_URL}/jobs`]);
  t.mock.timers.tick(1);
  await flushRequests();
  t.mock.timers.tick(9_000);
  assert.deepEqual(calls, [`${API_URL}/jobs`, JOB_URL]);

  replyToFirstPoll(Response.json({ job_id: JOB_ID, status: "running" }));
  await flushRequests();
  t.mock.timers.tick(3_000);
  assert.deepEqual(await result, quotes);
  t.mock.timers.tick(360_000);
  assert.deepEqual(calls, [`${API_URL}/jobs`, JOB_URL, JOB_URL, `${JOB_URL}/result`]);
  assert.deepEqual(progress, [[JOB_ID, "queued"], [JOB_ID, "running"]]);
});

test("завершает опрос при failed и сохраняет сообщение скрапера", async (t) => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const fetchMock = t.mock.method(globalThis, "fetch", (url) => {
    if (url === `${API_URL}/jobs`) return Response.json({ job_id: JOB_ID }, { status: 202 });
    assert.equal(url, JOB_URL);
    return Response.json({ job_id: JOB_ID, status: "failed", error: "Не удалось собрать цитаты" });
  });
  const result = assert.rejects(
    runJob(API_URL, SOURCE_URL, new AbortController().signal, () => {}),
    { message: "Не удалось собрать цитаты" },
  );
  await flushRequests();
  t.mock.timers.tick(3_000);
  await result;
  t.mock.timers.tick(360_000);
  assert.equal(fetchMock.mock.callCount(), 2);
});

test("общий тайм-аут прерывает зависший HTTP-запрос", async (t) => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const fetchMock = t.mock.method(globalThis, "fetch", (_, { signal }) => {
    return new Promise((_, reject) => {
      signal.addEventListener("abort", () => reject(signal.reason), { once: true });
    });
  });
  const result = assert.rejects(
    runJob(API_URL, SOURCE_URL, new AbortController().signal, () => {}),
    /Превышено время ожидания/,
  );
  t.mock.timers.tick(359_999);
  assert.equal(fetchMock.mock.calls[0].arguments[1].signal.aborted, false);
  t.mock.timers.tick(1);
  await result;
  assert.equal(fetchMock.mock.calls[0].arguments[1].signal.aborted, true);
});

test("отмена во время задержки предотвращает первый опрос", async (t) => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const fetchMock = t.mock.method(globalThis, "fetch", () => {
    return Response.json({ job_id: JOB_ID }, { status: 202 });
  });
  const controller = new AbortController();
  const result = assert.rejects(runJob(API_URL, SOURCE_URL, controller.signal, () => {}), {
    name: "AbortError",
  });
  await flushRequests();
  controller.abort();
  t.mock.timers.tick(360_000);
  await result;
  assert.equal(fetchMock.mock.callCount(), 1);
});

test("уже отменённое задание не выполняет запросы", async (t) => {
  const fetchMock = t.mock.method(globalThis, "fetch", () => Response.json({}));
  const controller = new AbortController();
  const reason = new Error("Сбор отменён");
  controller.abort(reason);
  await assert.rejects(runJob(API_URL, SOURCE_URL, controller.signal, () => {}), (error) => error === reason);
  assert.equal(fetchMock.mock.callCount(), 0);
});

test("передаёт причину отмены активному запросу", async (t) => {
  const fetchMock = t.mock.method(globalThis, "fetch", (_, { signal }) => {
    return new Promise((_, reject) => {
      signal.addEventListener("abort", () => reject(signal.reason), { once: true });
    });
  });
  const controller = new AbortController();
  const reason = new Error("Сбор отменён");
  const result = assert.rejects(
    runJob(API_URL, SOURCE_URL, controller.signal, () => {}),
    (error) => error === reason,
  );
  controller.abort(reason);
  await result;
  assert.equal(fetchMock.mock.calls[0].arguments[1].signal.reason, reason);
});

test("после завершения снимает подписку на отмену и таймер", async (t) => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const fetchMock = t.mock.method(globalThis, "fetch", () => Response.json({}, { status: 503 }));
  const controller = new AbortController();
  await assert.rejects(runJob(API_URL, SOURCE_URL, controller.signal, () => {}), /HTTP 503/);
  const requestSignal = fetchMock.mock.calls[0].arguments[1].signal;
  controller.abort();
  t.mock.timers.tick(360_000);
  assert.equal(requestSignal.aborted, false);
});

test("показывает detail для HTTP-ошибки и отдельное сообщение для сбоя сети", async (t) => {
  const fetchMock = t.mock.method(globalThis, "fetch", () => {
    return Response.json({ detail: "Укажите допустимый URL" }, { status: 422 });
  });
  const signal = new AbortController().signal;
  await assert.rejects(runJob(API_URL, SOURCE_URL, signal, () => {}), {
    message: "Укажите допустимый URL",
  });
  fetchMock.mock.mockImplementation(() => {
    throw new TypeError("fetch failed");
  });
  await assert.rejects(runJob(API_URL, SOURCE_URL, signal, () => {}), /Не удалось связаться с API/);
});
