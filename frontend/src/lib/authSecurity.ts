export const PASSWORD_MIN_CHARACTERS = 12;
export const PASSWORD_MAX_BYTES = 72;

/** Match the server's Unicode character count and bcrypt byte limit. */
export function passwordPolicyError(password: string): string {
  if (Array.from(password).length < PASSWORD_MIN_CHARACTERS) {
    return "Use at least 12 characters. A longer, unique passphrase works well.";
  }
  if (new TextEncoder().encode(password).length > PASSWORD_MAX_BYTES) {
    return "Password is too long. Use up to 72 bytes; emoji and accented letters can use more than one byte.";
  }
  return "";
}

/** Tokens stay in memory; remove them from both URL formats before rendering links. */
export function readRecoveryLink(search: string, hash: string) {
  const query = new URLSearchParams(search);
  const fragment = new URLSearchParams(hash.replace(/^#/, ""));
  const values = [...query.getAll("token"), ...fragment.getAll("token")];
  query.delete("token");
  fragment.delete("token");
  const token = values.length === 1 && /^[A-Za-z0-9_-]{20,200}$/.test(values[0]) ? values[0] : "";
  return {
    token,
    tokenPresent: values.length > 0,
    invalid: values.length > 0 && !token,
    cleanSearch: query.size ? `?${query}` : "",
    cleanHash: fragment.size ? `#${fragment}` : "",
  };
}
