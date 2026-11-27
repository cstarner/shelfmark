"""Search terms for MyAnonamouse.

MAM requires every query word to match its catalogue, so one word the tracker does not
have - a series prefix, a "1" volume number, an author credited differently - turns a book
it holds into zero results. Measured through Prowlarr: "Magic: The Gathering - Ravnica -
War of the Spark: 1 Greg Weisman" finds nothing, "War of the Spark Greg Weisman" finds it.
"""

from __future__ import annotations

import re

_SERIES_WORD = r"(?:book|vol(?:ume)?|part|no)\.?"
_NUMBER = r"\d+(?:\.\d+)?"

# Only a number set off from the title counts: "Fahrenheit 451" and "Catch-22" keep theirs.
_SERIES_NUMBER = re.compile(
    rf"""(?ix)
    (?:
        \s+[-\u2013\u2014]\s+(?:{_SERIES_WORD}\s*|\#\s*)?{_NUMBER}
      | \s*[:,]\s*(?:{_SERIES_WORD}\s*|\#\s*)?{_NUMBER}
      | \s*[(\[]\s*(?:{_SERIES_WORD}\s*|\#\s*)?{_NUMBER}\s*[)\]]
      | \s*\#\s*{_NUMBER}
      | \s+(?:book|vol(?:ume)?)\.?\s*{_NUMBER}
    )\s*$
    """
)
# Spaced dashes only, so hyphenated words survive.
_SEGMENT_SEPARATOR = re.compile(r"\s+[-–—]\s+")
_SERIES_PREFIX_SEPARATOR = r"\s*(?::|\s[-–—])\s*"
# An apostrophe inside a word stays ("Ender's"); every other non-word character goes.
_NON_WORD = re.compile(r"(?!(?<=\w)'(?=\w))[^\w\s]|_")
_NAME_SUFFIXES = {"jr", "sr", "ii", "iii", "iv", "v", "phd", "md"}


def search_terms(text: str) -> str:
    """Punctuation-free words, apostrophes inside words aside."""
    text = text.replace("’", "'")
    return " ".join(_NON_WORD.sub(" ", text).split())


def _is_genre_descriptor(text: str) -> bool:
    """Whether a subtitle only names the kind of book: "A Novel", "An Epic Fantasy".

    The same test as calibrain/shelfmark#1782's core.text_match.is_genre_descriptor.
    """
    normalized = text.strip().lower()

    # e.g. "A Novel", "An Epic Fantasy", etc. These add noise to indexer queries.
    if normalized in {"a novel", "a novella", "a story", "a memoir"}:
        return True

    # Descriptive subtitles like "A [Name] Novel", "An [Name] Mystery", etc.
    genre_words = (
        "novel",
        "novella",
        "story",
        "memoir",
        "tale",
        "thriller",
        "mystery",
        "romance",
        "adventure",
        "epic",
        "saga",
        "chronicle",
        "fantasy",
        "novel-in-stories",
    )
    genre_pattern = "|".join(re.escape(w) for w in genre_words)
    return bool(re.match(rf"^an?\s+.+\s+({genre_pattern})$", normalized))


def core_title(title: str, series_name: str | None = None) -> str:
    """The title without its series prefix, trailing series number or genre subtitle.

    Returns the input unchanged when stripping would leave nothing.
    """
    original = " ".join(title.split())
    stripped = original
    if series_name:
        series = re.escape(" ".join(series_name.split()))
        stripped = re.sub(rf"(?i)^{series}{_SERIES_PREFIX_SEPARATOR}", "", stripped)
    # Trailing volume numbers and genre subtitles, in any order, before picking the last
    # segment: "Dune - Book 1 - A Novel" and "Dune - A Novel - #1" are both "Dune".
    while True:
        trimmed = _SERIES_NUMBER.sub("", stripped)
        separators = list(_SEGMENT_SEPARATOR.finditer(trimmed))
        if separators and _is_genre_descriptor(trimmed[separators[-1].end() :]):
            trimmed = trimmed[: separators[-1].start()]
        if trimmed == stripped:
            break
        stripped = trimmed
    stripped = _SEGMENT_SEPARATOR.split(stripped)[-1].strip()
    return stripped or original


def surname(author: str) -> str:
    """The last name of an author, skipping a generational or degree suffix."""
    words = search_terms(author).split()
    while len(words) > 1 and words[-1].lower() in _NAME_SUFFIXES:
        words.pop()
    return words[-1] if words else ""


def mam_query(title: str, author: str, series_name: str | None = None) -> str:
    """The first query MAM is sent for a book."""
    return search_terms(f"{core_title(title, series_name)} {author}")


def mam_fallback_queries(
    title: str,
    author: str,
    isbns: list[str],
    *,
    series_name: str | None = None,
    already_sent: set[str] | None = None,
) -> list[str]:
    """Looser queries to try, in order, once the first ones found nothing.

    The title loses its subtitle and the author shrinks to a surname, which survives a
    tracker that credits "J. Robert King" as "J Robert King" or "Robert King". Then one
    ISBN. Each query is another MAM request, and Prowlarr disables the indexer after
    repeated failures, so this list stays short.
    """
    main_title = core_title(title, series_name).split(":", 1)[0]
    candidates = [search_terms(f"{main_title} {surname(author)}")]
    if isbns:
        candidates.append(isbns[0])

    sent = {q.lower() for q in already_sent or set()}
    queries: list[str] = []
    for query in candidates:
        if query and query.lower() not in sent:
            sent.add(query.lower())
            queries.append(query)
    return queries
