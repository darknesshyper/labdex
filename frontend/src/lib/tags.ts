/** Filtering by tag (#100). The selection is in the address (`?tag=media&tag=family`), so a
 *  filtered page can be bookmarked and shared. */
import { page } from "$app/state";

export const selectedTags = () => page.url.searchParams.getAll("tag");

/** An entry matches when it has every selected tag. */
export const matchesTags = (tags: string[] | undefined, selected: string[]) =>
  selected.every((s) => tags?.includes(s));

export const uniqueTags = (lists: (string[] | undefined)[]) =>
  [...new Set(lists.flatMap((l) => l ?? []))].sort((a, b) => a.localeCompare(b));
