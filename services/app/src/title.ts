import { useEffect } from "preact/hooks";

// The title after a move inside the app; pre-rendering writes it into each file.
export function useTitle(title: string) {
  useEffect(() => {
    document.title = `${title} · namuroh`;
  }, [title]);
}
