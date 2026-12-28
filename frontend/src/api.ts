import type { Quote } from "./types.ts";

const POLL_INTERVAL_MS = 3_000;
const JOB_TIMEOUT_MS = 360_000;
const INVALID_RESPONSE = "API вернул ответ в неожиданном формате.";
const NETWORK_ERROR = "Не удалось связаться с API. Проверьте подключение и доступность сервера.";

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null;
}

function isQuote(value: unknown): value is Quote {
  return (
    isRecord(value) &&
    typeof value.text === "string" &&
    value.text.trim().length > 0 &&
    typeof value.author === "string" &&
    value.author.trim().length > 0 &&
    Array.isArray(value.tags) &&
    value.tags.every((tag) => typeof tag === "string")
  );
}

function validateApiUrl(configuredUrl: string): string {
  if (!configuredUrl.trim()) {
    throw new Error("Для этой сборки не указан адрес API (VITE_API_URL).");
  }
  const invalidUrl = "Укажите HTTP(S) URL API без учётных данных, параметров и фрагмента.";
  let url: URL;
  try {
    url = new URL(configuredUrl);
  } catch {
    throw new Error(invalidUrl);
  }
  if (!["http:", "https:"].includes(url.protocol) || url.username || url.password || url.search || url.hash) {
    throw new Error(invalidUrl);
  }
  return url.href.replace(/\/+$/, "");
}

async function requestJson(
  url: string,
  signal: AbortSignal,
  expectedStatus: number,
  init: RequestInit = {},
): Promise<unknown> {
  signal.throwIfAborted();
  let response: Response;
  let payload: unknown;
  try {
    response = await fetch(url, { ...init, signal, cache: "no-store" });
    payload = await response.json().catch((error: unknown) => {
      if (!(error instanceof SyntaxError)) throw error;
      return null;
    });
  } catch {
    signal.throwIfAborted();
    throw new Error(NETWORK_ERROR);
  }
  signal.throwIfAborted();
  if (response.status !== expectedStatus) {
    const detail = isRecord(payload) && typeof payload.detail === "string" && payload.detail.trim();
    throw new Error(detail || `API отклонил запрос (HTTP ${response.status}).`);
  }
  return payload;
}

function waitForNextPoll(signal: AbortSignal): Promise<void> {
  return new Promise((resolve, reject) => {
    signal.throwIfAborted();
    const timer = setTimeout(() => {
      signal.removeEventListener("abort", cancel);
      resolve();
    }, POLL_INTERVAL_MS);
    function cancel() {
      clearTimeout(timer);
      reject(signal.reason);
    }
    signal.addEventListener("abort", cancel, { once: true });
  });
}

export async function runJob(
  apiUrl: string,
  url: string,
  callerSignal: AbortSignal,
  onProgress: (jobId: string, status: "queued" | "running") => void,
): Promise<Quote[]> {
  callerSignal.throwIfAborted();
  const baseUrl = validateApiUrl(apiUrl);
  const controller = new AbortController();
  const { signal } = controller;
  const cancel = () => controller.abort(callerSignal.reason);
  callerSignal.addEventListener("abort", cancel, { once: true });
  const timeoutError = new Error("Превышено время ожидания. Попробуйте запустить сбор ещё раз.");
  const timer = setTimeout(() => controller.abort(timeoutError), JOB_TIMEOUT_MS);
  try {
    const created = await requestJson(`${baseUrl}/jobs`, signal, 202, {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ url }),
    });
    if (!isRecord(created) ||
        typeof created.job_id !== "string" ||
        !/^[A-Za-z0-9_-]{1,64}$/.test(created.job_id)) {
      throw new Error(INVALID_RESPONSE);
    }

    const jobId = created.job_id;
    const jobUrl = `${baseUrl}/jobs/${jobId}`;
    onProgress(jobId, "queued");

    // Задержка начинается после ответа, поэтому запросы статуса не перекрываются.
    while (true) {
      await waitForNextPoll(signal);
      const job = await requestJson(jobUrl, signal, 200);
      if (!isRecord(job) || job.job_id !== jobId) throw new Error(INVALID_RESPONSE);

      switch (job.status) {
        case "queued":
        case "running":
          onProgress(jobId, job.status);
          break;
        case "failed":
          throw new Error(
            typeof job.error === "string" && job.error.trim() ? job.error : "Не удалось собрать цитаты.",
          );
        case "done": {
          const result = await requestJson(`${jobUrl}/result`, signal, 200);
          if (!Array.isArray(result) || !result.length || !result.every(isQuote)) {
            throw new Error(INVALID_RESPONSE);
          }
          return result;
        }
        default:
          throw new Error(INVALID_RESPONSE);
      }
    }
  } finally {
    clearTimeout(timer);
    callerSignal.removeEventListener("abort", cancel);
  }
}
