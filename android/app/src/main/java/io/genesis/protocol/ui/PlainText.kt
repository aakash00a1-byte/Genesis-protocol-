package io.genesis.protocol.ui

/**
 * The backend is asked for plain prose, but a model sometimes still emits
 * markdown, and a chat bubble renders raw text.
 *
 * This stripper is deliberately narrow: it removes *paired* emphasis, code
 * markers and heading marks, and leaves alone anything that merely looks like
 * a marker - `snake_case`, `__init__`, `2 * 3`, `*args`. Blanket removal of
 * `*` and `_` would damage exactly those.
 */
private val FENCE = Regex("^\\s{0,3}```.*$", RegexOption.MULTILINE)

private val INLINE_CODE = Regex("`([^`\n]+)`")

private val BOLD_STAR = Regex("\\*\\*(?=\\S)([^*\n]+?)(?<=\\S)\\*\\*")

// Double underscores are only emphasis when the wrapped text reads as prose.
// A code identifier never contains a space, so `__init__` survives.
private val BOLD_UNDER = Regex("(?<![\\w])__(?=\\S)([^_\n]*\\s[^_\n]*?)(?<=\\S)__(?![\\w])")

private val ITALIC_STAR = Regex("(?<![\\w*])\\*(?=[^\\s*])([^*\n]+?)(?<=[^\\s*])\\*(?![\\w*])")

private val ITALIC_UNDER = Regex("(?<![\\w])_(?=[^\\s_])([^_\n]+?)(?<=[^\\s_])_(?![\\w])")

private val HEADING = Regex("^\\s{0,3}#{1,6}\\s+", RegexOption.MULTILINE)

private val BLOCKQUOTE = Regex("^\\s{0,3}>\\s?", RegexOption.MULTILINE)

fun plainText(raw: String): String = raw
    .replace("\r\n", "\n")
    .replace(FENCE, "")
    .replace(INLINE_CODE, "$1")
    .replace(BOLD_STAR, "$1")
    .replace(BOLD_UNDER, "$1")
    .replace(ITALIC_STAR, "$1")
    .replace(ITALIC_UNDER, "$1")
    .replace(HEADING, "")
    .replace(BLOCKQUOTE, "")
    .trim()
