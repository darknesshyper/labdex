import { ApiError } from "./api";

/**
 * Loads data for a page and keeps its state in one place. Call it while the component is set
 * up; it loads again when a value that `fetch` reads (such as an id from the address) changes.
 * While loading, `data` and `error` are null, so a page never shows the previous entry, and an
 * answer that arrives after a newer request is dropped.
 */
export function load<T>(fetch: () => Promise<T>) {
  let data = $state.raw<T | null>(null);
  let error = $state.raw<Error | null>(null);

  $effect(() => {
    let current = true;
    data = null;
    error = null;
    fetch().then(
      (d) => {
        if (current) data = d;
      },
      (e) => {
        if (current) error = e instanceof Error ? e : new Error(String(e));
      },
    );
    return () => {
      current = false;
    };
  });

  return {
    get data() {
      return data;
    },
    /** For pages whose changes are answered with the whole new state. */
    set data(value) {
      data = value;
    },
    get error() {
      return error;
    },
  };
}

/** The address names something that does not exist (404) or is not an id at all (422). */
export const isNotFound = (error: Error) =>
  error instanceof ApiError && (error.status === 404 || error.status === 422);
