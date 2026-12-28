import { useEffect, useState } from "react";
import type { FormEvent } from "react";
import { Icon, QuoteMark } from "./components/Icon";
import { QuoteResults } from "./components/QuoteResults";
import { PUBLIC_URL } from "./types";
import type { JobStatus } from "./types";
import { useJob } from "./useJob";

type Theme = "light" | "dark";

const THEME_STORAGE_KEY = "quotes-theme";

const jobMessages: Record<JobStatus, { title: string; details: string }> = {
    idle: { title: "Ожидает запуска", details: "Укажите адрес страницы и запустите сбор." },
    submitting: { title: "Отправляем задание", details: "Подключаемся к сервису сбора цитат." },
    queued: { title: "В очереди", details: "Задание ждёт свободного воркера." },
    running: { title: "Собираем цитаты", details: "Статус обновляется автоматически." },
    done: { title: "Готово", details: "Собранные цитаты доступны ниже." },
    failed: { title: "Сбор не завершился", details: "Не удалось выполнить задание." },
};

function readTheme(): Theme {
    try {
        const savedTheme = localStorage.getItem(THEME_STORAGE_KEY);
        if (savedTheme === "light" || savedTheme === "dark") {
            return savedTheme;
        }
    } catch {
        // При недоступном хранилище используем настройку системы.
    }
    return window.matchMedia("(prefers-color-scheme: dark)").matches ? "dark" : "light";
}

function formatTime(seconds: number) {
    const minutes = Math.floor(seconds / 60);
    return `${String(minutes).padStart(2, "0")}:${String(seconds % 60).padStart(2, "0")}`;
}

export default function App() {
    const [theme, setTheme] = useState(readTheme);
    const [url, setUrl] = useState(PUBLIC_URL);
    const [run, setRun] = useState(0);
    const [clipboardFeedback, setClipboardFeedback] = useState<{ jobId: string; copied: boolean } | null>(null);
    const { status, jobId, quotes, error, elapsedSeconds, start } = useJob();
    const isBusy = status === "submitting" || status === "queued" || status === "running";
    const message = jobMessages[status];
    const currentClipboard = clipboardFeedback?.jobId === jobId ? clipboardFeedback : null;
    const themeLabel = theme === "light" ? "Включить тёмную тему" : "Включить светлую тему";

    useEffect(() => {
        document.documentElement.dataset.theme = theme;
    }, [theme]);

    function toggleTheme() {
        const nextTheme = theme === "light" ? "dark" : "light";
        setTheme(nextTheme);
        try {
            localStorage.setItem(THEME_STORAGE_KEY, nextTheme);
        } catch {
            // Переключение темы работает и без локального хранилища.
        }
    }

    function submit(event: FormEvent<HTMLFormElement>) {
        event.preventDefault();
        if (isBusy || !url.trim()) {
            return;
        }
        setClipboardFeedback(null);
        setRun(current => current + 1);
        void start(url.trim());
    }

    async function copyJobId(id: string) {
        try {
            await navigator.clipboard.writeText(id);
            setClipboardFeedback({ jobId: id, copied: true });
        } catch {
            setClipboardFeedback({ jobId: id, copied: false });
        }
    }

    return (
        <div className="app">
            <header className="site-header">
                <div className="layout header-content">
                    <div className="brand">
                        <span className="brand-mark"><QuoteMark /></span>
                        Цитатник
                    </div>
                    <button className="button button-outline icon-button theme-toggle" type="button"
                        onClick={toggleTheme} aria-label={themeLabel} title={themeLabel}>
                        <Icon name={theme === "light" ? "moon" : "sun"} />
                    </button>
                </div>
            </header>

            <main className="layout main-content">
                <section className="hero" aria-labelledby="page-title">
                    <div className="hero-content">
                        <h1 id="page-title">Сборщик цитат</h1>
                        <p>Соберите цитаты со страницы Quotes to Scrape. Просматривайте тексты, авторов и теги или скачайте результат в JSON.</p>
                    </div>
                    <div className="hero-illustration" aria-hidden="true">
                        <div className="hero-ring hero-ring-outer" />
                        <div className="hero-ring hero-ring-inner" />
                        <div className="hero-quote"><QuoteMark /></div>
                        <span className="hero-star hero-star-top">✦</span>
                        <span className="hero-star hero-star-bottom">✧</span>
                    </div>
                </section>

                <div className="workspace">
                    <section className="panel source-panel" aria-labelledby="source-heading">
                        <h2 id="source-heading">Источник</h2>
                        <form onSubmit={submit}>
                            <label htmlFor="source-url">Адрес страницы</label>
                            <div className="form-controls">
                                <div className="url-control">
                                    <Icon name="link" />
                                    <input id="source-url" type="url" required value={url}
                                        onChange={event => setUrl(event.target.value)} readOnly={isBusy}
                                        aria-describedby="source-hint" spellCheck={false} autoComplete="url" />
                                </div>
                                <button className="button button-primary" type="submit" disabled={isBusy}>
                                    {status === "failed" ? "Повторить запуск" : "Запустить сбор"}
                                    <Icon name="arrow" />
                                </button>
                            </div>
                            <p id="source-hint" className="source-hint">Поддерживается страница Quotes to Scrape с прокруткой.</p>
                        </form>
                    </section>

                    <section className="panel job-panel" aria-labelledby="job-heading">
                        <div className="job-header">
                            <h2 id="job-heading">Состояние задания</h2>
                            {status !== "idle" && (
                                <span className="job-time"><Icon name="clock" /> <span className="sr-only">Время выполнения </span>{formatTime(elapsedSeconds)}</span>
                            )}
                        </div>
                        <div className="job-message" role="status" aria-atomic="true">
                            <span className={`status-pill status-${status}`}>
                                {status === "done" ? <Icon name="check" /> : status === "failed" ? <Icon name="alert" /> : <span className="status-dot" aria-hidden="true" />}
                                {message.title}
                            </span>
                            <p>{status === "failed" ? error || message.details : message.details}</p>
                        </div>
                        {jobId && (
                            <div className="job-details">
                                <div className="job-id">
                                    <span>ID задания</span>
                                    <code>{jobId}</code>
                                </div>
                                <button className="button button-outline icon-button" type="button"
                                    onClick={() => void copyJobId(jobId)}
                                    aria-label="Скопировать ID задания" title="Скопировать ID задания">
                                    <Icon name={currentClipboard?.copied ? "check" : "copy"} />
                                </button>
                            </div>
                        )}
                        <div className="clipboard-feedback" role="status">
                            {currentClipboard && (currentClipboard.copied ? "ID скопирован" : "Выделите ID и скопируйте его вручную.")}
                        </div>
                    </section>
                </div>

                <QuoteResults key={run} status={status} quotes={quotes} jobId={jobId} />
            </main>
        </div>
    );
}
