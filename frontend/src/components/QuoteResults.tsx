import { useLayoutEffect, useRef, useState } from "react";
import type { JobStatus, Quote } from "../types";
import { Icon, QuoteMark } from "./Icon";

const PAGE_SIZE = 10;
const quoteForms = ["цитата", "цитаты", "цитат"];
const pluralRules = new Intl.PluralRules("ru");

function describeCount(count: number) {
    const category = pluralRules.select(count);
    const form = category === "one" ? 0 : category === "few" ? 1 : 2;
    return `${count.toLocaleString("ru-RU")} ${quoteForms[form]}`;
}

function downloadQuotes(quotes: Quote[], jobId: string | null) {
    const file = new Blob([JSON.stringify(quotes, null, 2) + "\n"], { type: "application/json" });
    const objectUrl = URL.createObjectURL(file);
    const link = document.createElement("a");
    link.href = objectUrl;
    link.download = jobId ? `quotes-${jobId}.json` : "quotes.json";
    document.body.append(link);
    link.click();
    link.remove();
    window.setTimeout(() => URL.revokeObjectURL(objectUrl), 1000);
}

interface ResultsProps {
    status: JobStatus;
    quotes: Quote[];
    jobId: string | null;
}

export function QuoteResults({ status, quotes, jobId }: ResultsProps) {
    const [page, setPage] = useState(1);
    const headingRef = useRef<HTMLHeadingElement>(null);
    const shouldFocusHeading = useRef(false);
    const pageCount = Math.ceil(quotes.length / PAGE_SIZE);
    const startIndex = (page - 1) * PAGE_SIZE;
    const visibleQuotes = quotes.slice(startIndex, startIndex + PAGE_SIZE);
    const completed = status === "done";

    useLayoutEffect(() => {
        const heading = headingRef.current;
        if (!shouldFocusHeading.current || !heading) return;

        shouldFocusHeading.current = false;
        heading.focus({ preventScroll: true });
        const reducedMotion = window.matchMedia("(prefers-reduced-motion: reduce)").matches;
        heading.scrollIntoView({ block: "start", behavior: reducedMotion ? "instant" : "smooth" });
    }, [page]);

    function changePage(nextPage: number) {
        if (nextPage < 1 || nextPage > pageCount) return;

        shouldFocusHeading.current = true;
        setPage(nextPage);
    }

    return (
        <section className="results" aria-labelledby="results-heading">
            <div className="results-header">
                <div>
                    <h2 id="results-heading" ref={headingRef} tabIndex={-1}>Результаты</h2>
                    {completed && <p>{describeCount(quotes.length)}</p>}
                </div>
                {completed && (
                    <button className="button button-outline" type="button" onClick={() => downloadQuotes(quotes, jobId)}>
                        <Icon name="download" /> Скачать JSON
                    </button>
                )}
            </div>

            {completed && quotes.length > 0 ? (
                <>
                    <ul className="quotes-grid" aria-label="Собранные цитаты">
                        {visibleQuotes.map((quote, index) => (
                            <li className="quote-card" key={startIndex + index}>
                                <figure>
                                    <QuoteMark />
                                    <blockquote lang="en">{quote.text}</blockquote>
                                    <figcaption lang="en">{quote.author}</figcaption>
                                </figure>
                                {quote.tags.length > 0 && (
                                    <ul className="tags" aria-label="Теги" lang="en">
                                        {quote.tags.map((tag, tagIndex) => <li key={tagIndex}>{tag}</li>)}
                                    </ul>
                                )}
                            </li>
                        ))}
                    </ul>
                    {pageCount > 1 && (
                        <nav className="pagination" aria-label="Страницы результатов">
                            <button className="button button-outline icon-button" type="button"
                                aria-label="Предыдущая страница" aria-disabled={page === 1}
                                onClick={() => changePage(page - 1)}>
                                <Icon name="back" />
                            </button>
                            <span role="status">Страница {page} из {pageCount}</span>
                            <button className="button button-outline icon-button" type="button"
                                aria-label="Следующая страница" aria-disabled={page === pageCount}
                                onClick={() => changePage(page + 1)}>
                                <Icon name="arrow" />
                            </button>
                        </nav>
                    )}
                </>
            ) : (
                <div className="empty-results">
                    <span className="empty-icon"><Icon name="document" /></span>
                    <p>{completed ? "Цитаты не найдены" : "Пока нет цитат"}</p>
                    <span>{emptyDescription[status]}</span>
                </div>
            )}
        </section>
    );
}

const emptyDescription: Record<JobStatus, string> = {
    idle: "Запустите сбор, чтобы увидеть цитаты, авторов и теги.",
    submitting: "Результаты появятся после завершения сбора.",
    queued: "Результаты появятся после завершения сбора.",
    running: "Результаты появятся после завершения сбора.",
    failed: "Повторите запуск, чтобы получить результаты.",
    done: "На странице не оказалось цитат.",
};
