import { useEffect, useRef, useState } from "react";
import { runJob } from "./api";
import type { JobStatus, Quote } from "./types";

const API_URL = import.meta.env.VITE_API_URL ??
  (import.meta.env.DEV ? "http://127.0.0.1:8000" : "");

interface JobState {
  status: JobStatus;
  jobId: string | null;
  quotes: Quote[];
  error: string | null;
  elapsedSeconds: number;
}

const INITIAL_STATE: JobState = {
  status: "idle",
  jobId: null,
  quotes: [],
  error: null,
  elapsedSeconds: 0,
};

export function useJob() {
  const [state, setState] = useState(INITIAL_STATE);
  const activeJob = useRef<AbortController | null>(null);

  useEffect(() => () => {
    activeJob.current?.abort();
  }, []);

  async function start(url: string): Promise<void> {
    if (activeJob.current) return;
    const controller = new AbortController();
    activeJob.current = controller;
    setState({ ...INITIAL_STATE, status: "submitting" });

    const startedAt = performance.now();
    const elapsedSeconds = () => Math.floor((performance.now() - startedAt) / 1000);
    const elapsedTimer = setInterval(() => {
      setState((current) => ({ ...current, elapsedSeconds: elapsedSeconds() }));
    }, 1000);

    try {
      const quotes = await runJob(API_URL, url, controller.signal, (jobId, status) => {
        setState((current) => ({ ...current, jobId, status }));
      });
      if (!controller.signal.aborted) {
        setState((current) => ({ ...current, status: "done", quotes, elapsedSeconds: elapsedSeconds() }));
      }
    } catch (error) {
      if (!controller.signal.aborted) {
        const message = error instanceof Error ? error.message : "Не удалось выполнить запрос.";
        setState((current) => ({ ...current, status: "failed", error: message, elapsedSeconds: elapsedSeconds() }));
      }
    } finally {
      clearInterval(elapsedTimer);
      activeJob.current = null;
    }
  }

  return { ...state, start };
}
