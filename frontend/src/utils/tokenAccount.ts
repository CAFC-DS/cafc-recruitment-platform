// Claims identify renewal only; API authorization still validates the token.
export const tokenAccount = (token: string | null): string | null => {
  if (!token) return null;
  try {
    const part = token.split(".")[1].replace(/-/g, "+").replace(/_/g, "/");
    const claims = JSON.parse(atob(part));
    return typeof claims.sub === "string" && claims.user_id != null
      ? JSON.stringify([claims.sub, claims.user_id]) : null;
  } catch { return null; }
};
