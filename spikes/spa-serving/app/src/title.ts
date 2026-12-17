import { useEffect } from "preact/hooks";

// The title for in-app moves; pre-rendering writes it into each file.
export function useTitle(title: string) {
  useEffect(() => {
    document.title = `${title} · namuroh`;
  }, [title]);
}
