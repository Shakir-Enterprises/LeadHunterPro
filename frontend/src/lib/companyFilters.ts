const REFINEMENT_KEYS = ["recommendation", "bound", "min_score", "source", "tag", "date", "crm_status"];

/** Reset refinements while retaining the folder/import/search the user opened. */
export function clearCompanyRefinements(params: URLSearchParams): URLSearchParams {
  const next = new URLSearchParams(params);
  REFINEMENT_KEYS.forEach((key) => next.delete(key));
  return next;
}

export function isCompanyScoreValid(value: string): boolean {
  if (value === "") return true;
  return value.trim() !== "" && Number.isFinite(Number(value)) && Number(value) >= 0 && Number(value) <= 10;
}
