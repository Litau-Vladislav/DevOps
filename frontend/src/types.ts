export const PUBLIC_URL = "https://quotes.toscrape.com/scroll";

export type JobStatus = "idle" | "submitting" | "queued" | "running" | "done" | "failed";

export interface Quote {
  text: string;
  author: string;
  tags: string[];
}
