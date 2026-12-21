/**
 * The letters on a person's avatar. A name gives its first two words' initials;
 * with no name the email's first letter stands in, because an account always has
 * one. null means there is nothing yet to show (the caller decides skeleton or "?").
 */
export function accountInitials(
  fullName: string | null | undefined,
  email: string | null | undefined,
): string | null {
  const words = (fullName ?? "").trim().split(/\s+/).filter(Boolean)
  if (words.length > 0) {
    return words.slice(0, 2).map((w) => w[0]!.toUpperCase()).join("")
  }
  const first = (email ?? "").trim().match(/[A-Za-z0-9]/)
  return first ? first[0].toUpperCase() : null
}

/** First word of the name, or null when the account has none. */
export function firstNameOf(fullName: string | null | undefined): string | null {
  return (fullName ?? "").trim().split(/\s+/)[0] || null
}
