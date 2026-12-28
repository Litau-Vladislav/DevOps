const paths = {
    arrow: <path d="M4 12h15m-6-6 6 6-6 6" />,
    back: <path d="M20 12H5m6-6-6 6 6 6" />,
    moon: <path d="M20.5 15.3A9 9 0 0 1 8.7 3.5a9 9 0 1 0 11.8 11.8Z" />,
    sun: <path d="M12 2v2m0 16v2M2 12h2m16 0h2M4.9 4.9l1.4 1.4m11.4 11.4 1.4 1.4m0-14.2-1.4 1.4M6.3 17.7l-1.4 1.4M16 12a4 4 0 1 1-8 0 4 4 0 0 1 8 0Z" />,
    link: <path d="m10 13.5 4-4M8 16l-1 1a3 3 0 0 1-4-4l4-4a3 3 0 0 1 4.2 0m1.6 6a3 3 0 0 0 4.2 0l4-4a3 3 0 0 0-4-4l-1 1" />,
    clock: <path d="M12 8v4l3 2m6-2a9 9 0 1 1-18 0 9 9 0 0 1 18 0Z" />,
    copy: <path d="M8 8V5a1 1 0 0 1 1-1h10a1 1 0 0 1 1 1v10a1 1 0 0 1-1 1h-3M5 8h10a1 1 0 0 1 1 1v10a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V9a1 1 0 0 1 1-1Z" />,
    check: <path d="m5 12 4 4L19 6" />,
    alert: <path d="M12 8v5m0 3h.01M21 12a9 9 0 1 1-18 0 9 9 0 0 1 18 0Z" />,
    download: <path d="M12 3v12m-5-5 5 5 5-5M4 16v3a1 1 0 0 0 1 1h14a1 1 0 0 0 1-1v-3" />,
    document: <path d="M14 3H6a1 1 0 0 0-1 1v16a1 1 0 0 0 1 1h12a1 1 0 0 0 1-1V8Zm0 0v5h5M8 12h8m-8 4h6" />,
};

export function Icon({ name }: { name: keyof typeof paths }) {
    return (
        <svg width="20" height="20" viewBox="0 0 24 24" fill="none" stroke="currentColor"
            strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
            {paths[name]}
        </svg>
    );
}

export function QuoteMark() {
    return (
        <svg width="36" height="30" viewBox="0 0 36 30" fill="currentColor" aria-hidden="true">
            <path d="M2 18.5C2 10.1 6.5 4.4 14 2l2 4.3c-4.1 1.7-6.4 4.5-6.6 8.5H16V28H2V18.5Zm18 0C20 10.1 24.5 4.4 32 2l2 4.3c-4.1 1.7-6.4 4.5-6.6 8.5H34V28H20V18.5Z" />
        </svg>
    );
}
