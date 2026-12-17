// A published page, as the pages service answers it. Stage 2 generates this
// from contracts/pages (ADR 0008); here it's written by hand.
export type PageData = {
  slug: string;
  title: string;
  description: string;
  markdown: string;
};

// What a pre-rendered file tells the app's first render: the page it holds,
// or that the address has none (the not-found page, served for any address).
export type Initial = { kind: "page"; page: PageData } | { kind: "missing"; path: string } | null;
