#!/usr/bin/env python3
"""Turn Haydock commentary markdown into retrieval-friendly headings.

The stored commentary is the source of truth. This module does not paraphrase
it. A file changes in only three ways:

1. A leading verse marker becomes a heading ``### <Book> <Chapter>:<Verse>``.
   Ranges keep their en dash (``Revelation 1:1–3``). ``&c.`` stays in the
   heading. A stray OCR digit that repeats the verse's last digit
   (``**14** **4** **.**``) is dropped. The words ``Ver.`` / ``Ve`` / ``r.``
   and the marker's terminating period are marker text, not commentary.
2. Entries are separated by a blank line. Trailing two-space soft breaks
   are removed. A continuation line stays a second paragraph of the same entry.
3. Adjacent emphasis spans that the EPUB converter split (``*Jesus C* *hrist*``)
   are joined. The space is removed only when the two sides are one word.
   Adjacent italic words keep the space (``*to his servant John.*``).

Join rule
---------
Spans of the same marker (``*...*`` or ``**...**``) separated by one space
become one span. The space stays unless a rule below says the boundary is
inside a word. Pieces are the trailing and leading letter-runs, so
``Fig-tr`` contributes ``tr``, not ``Figtr``.

Drop the space when:

* the left span ends with ``-`` or ``(`` (``sabbath-day``, ``(malleolis``)
* the left span ends with an apostrophe and the right side starts with ``s``
* the right span is only attaching punctuation (``.``, ``,``, ``;``, ``:``,
  ``?``, ``!``, ``)``, ``]``), not an ellipsis
* the right piece has no vowel, or is a single letter other than the words
  ``a`` / ``i`` / ``o`` after a real word (``waters``, ``they``, ``Juda``)
* the left piece is one letter other than ``a`` / ``A`` / ``I`` (``Christ``)
* the left piece is ``a`` / ``A`` / ``I`` and the right piece is not a lexicon
  word, but the two pieces together are (``Angels``, ``Israel``, ``against``).
  The space stays when the right piece is itself a lexicon word (``a bull``,
  ``I will``), and when neither the right piece nor the concatenation is a
  lexicon word (``a colt``, ``a vesture``). A reviewed fragment of a rare
  name is still joined through ``JOIN_PAIRS`` (``Achor``, ``Achinoam``,
  ``again``, ``Amen``, ``Afar``, ``Adam``, ``are``)
* the concatenation is a lexicon word (``into``, ``sheep``, ``were``)
* the pair is in ``JOIN_PAIRS`` (reviewed fragments such as ``or`` + ``kios``
  and long name splits such as ``Ocho`` + ``zath``)

Keep the space when:

* the right piece starts with a capital and the left piece is not a
  one-letter fragment (``to his servant John``, ``Hebrew Psalm``, ``time I``)
* the right piece is the one-letter word ``a``, ``i``, or ``o`` and the left
  piece is a real word (``to a man``, ``confessed a``)

* the pair is in ``KEEP_PHRASES`` (reviewed two-word phrases such as
  ``rude in``, ``a colt``, and ``a vesture``)
* the left piece is a function word and the concatenation is not a lexicon
  word (``the dust``, ``but filii``), unless ``JOIN_PAIRS`` says otherwise
* both pieces are lexicon words and the concatenation is not
* both pieces are unknown, both are at least four letters, and the pair is
  not in ``JOIN_PAIRS`` (rare words stay apart: ``nunc vero``)
* the left piece is a lexicon word and the right piece is an unknown string
  longer than three letters (``servant abideth``)

The lexicon is every letter-run that occurs at least ``LEXICON_MIN_COUNT``
times, compared case-insensitively. Single letters are excluded. Two-letter
tokens must also be in ``SHORT_WORD_ALLOWLIST``, so initials such as ``Wi.``
and ordinal fragments such as ``4th`` are not treated as words. A short token
that is almost always followed by a period (``Ver.``, ``Psa.``) is excluded
too. Running the reformatter twice changes nothing: the first pass leaves no
adjacent same-marker spans.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import logging
import re
import sys
from collections import Counter
from dataclasses import dataclass, field
from pathlib import Path
from typing import Iterable, Iterator, Mapping, Optional, Sequence

logger = logging.getLogger(__name__)

LEXICON_MIN_COUNT = 8
COMMENTARY_GLOB = "Bible_Book_*_Commentary.md"

# Left piece is one of these (casefold) and the concatenation is not itself
# a lexicon word: keep the space. Fragments that only look like function
# words are listed in JOIN_PAIRS and win over this set.
FUNCTION_WORDS = frozenset(
    {
        "a",
        "an",
        "the",
        "of",
        "to",
        "and",
        "in",
        "on",
        "or",
        "as",
        "at",
        "by",
        "for",
        "from",
        "with",
        "his",
        "her",
        "their",
        "its",
        "our",
        "your",
        "this",
        "that",
        "these",
        "those",
        "is",
        "are",
        "was",
        "were",
        "be",
        "been",
        "not",
        "but",
        "if",
        "it",
        "he",
        "she",
        "we",
        "they",
        "who",
        "whom",
        "which",
        "what",
        "when",
        "where",
        "into",
        "upon",
        "over",
        "after",
        "before",
        "than",
        "then",
        "so",
        "no",
        "nor",
        "yet",
        "also",
        "unto",
        "shall",
        "will",
        "may",
        "can",
        "hath",
        "have",
        "had",
        "thou",
        "thee",
        "thy",
        "ye",
        "you",
        "et",
        "de",
        "si",
        "ad",
        "ex",
        "ab",
        "est",
        "sed",
        "cum",
        "non",
        "per",
        "pro",
        "quod",
        "qui",
        "quia",
        "ut",
        "nec",
        "seu",
        "aut",
        "ac",
        "vel",
        "nam",
        "enim",
        "hic",
        "hoc",
        "nisi",
        "sine",
        "sub",
        "dum",
        "cui",
    }
)

# Two-letter tokens are initials (``Wi.``), ordinals (``4th``), and Roman
# numerals far more often than they are words. Only these may enter the lexicon.
SHORT_WORD_ALLOWLIST = FUNCTION_WORDS | {
    "us",
    "my",
    "do",
    "me",
    "up",
    "go",
    "am",
    "ox",
    "lo",
    "oh",
    "ah",
    "ha",
    "ho",
}

# Reviewed two-word phrases whose pieces are not both lexicon words.
# The space stays. Keys are casefolded letter-pieces.
KEEP_PHRASES = frozenset(
    {
        ("deo", "est"),
        ("monere", "et"),
        ("ignorat", "cui"),
        ("sacris", "intelligebatur"),
        ("intra", "suam"),
        ("nunc", "vero"),
        ("malitia", "supplet"),
        ("equus", "umbra"),
        ("favete", "linguis"),
        ("fruges", "consumere"),
        ("horreo", "vermem"),
        ("tumultuantium", "sæpe"),
        ("nisi", "magna"),
        ("joannis", "auctor"),
        ("tunc", "sentient"),
        ("dies", "unus"),
        ("servant", "abideth"),
        # Audited false fusions. ``rude`` plus the word ``in``, and the
        # article ``a`` plus a rare English word. The article rule below
        # also keeps any other ``a`` / ``A`` / ``I`` plus a word whose
        # concatenation is not in the lexicon.
        ("rude", "in"),
        ("a", "colt"),
        ("a", "vesture"),
    }
)

# Reviewed mid-word splits that the general rule would keep apart
# (a function word that is really a fragment, or two long unknown pieces
# of one name). Keys are casefolded letter-pieces.
JOIN_PAIRS = frozenset(
    {
        ("or", "kios"),
        ("be", "ne"),
        ("de", "dit"),
        ("as", "cendeth"),
        ("in", "exorable"),
        # Function word or article that is really the start of one word.
        ("so", "ccoth"),
        ("a", "far"),
        ("a", "dam"),
        ("a", "gain"),
        ("a", "re"),
        ("a", "men"),
        # Real names split after ``A``. The full word is below the lexicon
        # threshold (``Achor`` occurs seven times; ``Achinoam`` never occurs
        # as one token), so the article rule would otherwise keep the space.
        ("a", "chor"),
        ("a", "chinoam"),
        # Both pieces are at least four letters and are not lexicon words,
        # but they are one name or one word, reviewed in context.
        ("ocho", "zath"),
        ("putip", "hare"),
        ("whisp", "erer"),
        ("diaba", "llein"),
        ("suff", "etes"),
        ("dissi", "pabis"),
        ("aurich", "alco"),
        ("adon", "iram"),
        ("igno", "rances"),
        ("ahime", "lech"),
        ("tran", "sgressione"),
        ("cælic", "olasque"),
        ("obsec", "rationibus"),
        ("underst", "andeth"),
        ("minitant", "ibus"),
        ("consump", "tion"),
        ("circumdede", "runt"),
        ("vanita", "ntium"),
        ("experime", "ntally"),
        ("testam", "ento"),
        ("disgra", "cefully"),
        ("antecede", "ntly"),
        ("posue", "runt"),
        ("tric", "kling"),
        ("illum", "inated"),
        ("presb", "yteros"),
        ("cenez", "ites"),
        # A real short word plus the rest of a longer word.
        ("man", "drakes"),
        ("vales", "cere"),
    }
)

_LETTER_RUN = re.compile(r"[^\W\d_]+", re.UNICODE)
_BOLD_TOKEN = re.compile(r"\*\*([^*]+)\*\*")
_LEGACY_ENTRY = re.compile(r"^\*\*(?:\d+|Ver|Ve|V)\*\*")
_CHAPTER_HEADING = re.compile(r"^## Chapter (\d+)\s*$")
_RAG_HEADING = re.compile(r"^### (.+) (\d+):(.+)$")
_SAME_SPAN = re.compile(
    r"(\*\*|\*)([^*\n]+)\1 \1([^*\n]+)\1"
)
_RANGE = re.compile(r"(\d+)\s*[–—-]\s*(\d+)")
_OPEN_RANGE = re.compile(r"(\d+)\s*[–—-]\s*$")
_DIGITS = re.compile(r"\d+")
_AMP_C = frozenset({". &c.", ", &c.", "&c.", ". &c", ", &c"})
_ATTACH_PUNCT = frozenset({".", ",", ";", ":", "?", "!", ")", "]", ".\"", ".'"})
_VOWELS = frozenset("aeiouyæœáàâäãåéèêëíìîïóòôöõúùûüýÿ")
_VER_TOKENS = frozenset({"ver.", "ver", "ve", "v", "er.", "er", "r.", "r"})
_WORD_TOKEN = re.compile(r"[0-9]+|[^\W\d_]+", re.UNICODE)

# Bold tokens the heading transform deletes rather than moving into the heading.
_DELETED_MARKER_TOKENS = frozenset(
    {"Ver.", "Ver", "Ve", "V", "er.", "er", "r.", "r", "v"}
)


@dataclass
class Entry:
    """One commentary note after the heading transform."""

    chapter: int
    citation: str
    paragraphs: list[str]
    deleted_tokens: list[str] = field(default_factory=list)


@dataclass
class ReformatStats:
    """Counts from one reformat pass."""

    books: int = 0
    chapters: int = 0
    entries: int = 0
    continuations: int = 0
    split_word_joins: int = 0
    kept_space_merges: int = 0
    deleted_marker_tokens: int = 0


def build_lexicon(texts: Iterable[str], *, min_count: int = LEXICON_MIN_COUNT) -> frozenset[str]:
    """Return casefolded letter-runs that occur often enough to count as words.

    Single-letter tokens are excluded. They are initials (``S.``, ``H.``) far
    more often than they are the word ``a`` or ``I``, and those two are
    handled by name in the join rule.
    """
    counts: Counter[str] = Counter()
    period_follows: Counter[str] = Counter()
    for text in texts:
        plain = text.replace("*", "")
        for match in _LETTER_RUN.finditer(plain):
            token = match.group(0)
            if len(token) < 2:
                continue
            folded = token.casefold()
            counts[folded] += 1
            if match.end() < len(plain) and plain[match.end()] == ".":
                period_follows[folded] += 1
    words: set[str] = set()
    for word, count in counts.items():
        if count < min_count:
            continue
        if len(word) == 2 and word not in SHORT_WORD_ALLOWLIST:
            continue
        # "Psa." and "Ver." are abbreviations. A short token that is almost
        # always followed by a period is not a word the join rule should trust.
        if len(word) <= 3 and period_follows[word] / count >= 0.8:
            continue
        words.add(word)
    return frozenset(words)


def _alpha_tail(text: str) -> str:
    match = re.search(r"[^\W\d_]+$", text)
    return match.group(0) if match else ""


def _alpha_head(text: str) -> str:
    match = re.match(r"[^\W\d_]+", text)
    return match.group(0) if match else ""


def _has_vowel(text: str) -> bool:
    return any(char.casefold() in _VOWELS for char in text)


def _known(lexicon: frozenset[str], piece: str) -> bool:
    return piece.casefold() in lexicon


def join_decision(
    left: str, right: str, lexicon: frozenset[str]
) -> tuple[bool, str]:
    """Decide whether the space between two same-marker spans is inside a word.

    Returns:
        ``(True, reason)`` when the space is dropped, ``(False, reason)`` when
        it stays between two words.
    """
    if left.endswith("-"):
        return True, "hyphen"
    if left.endswith("("):
        return True, "open-paren"
    if re.search(r"[^\W\d_]['’]$", left) and right[:1].casefold() == "s":
        return True, "possessive"

    right_stripped = right.strip()
    if right_stripped in _ATTACH_PUNCT or (
        right_stripped != "" and all(char in ".,;:?!)]" for char in right_stripped)
    ):
        return True, "attach-punct"
    if right.startswith("…") or right.startswith("("):
        return False, "punct-space"

    left_piece = _alpha_tail(left)
    right_piece = _alpha_head(right)
    if not left_piece or not right_piece:
        return False, "non-letter-boundary"

    pair = (left_piece.casefold(), right_piece.casefold())
    concat = pair[0] + pair[1]
    if pair in KEEP_PHRASES:
        return False, "keep-phrase"
    if pair in JOIN_PAIRS:
        return True, "join-pair"
    # A capital on the right starts a new word ("Hebrew Psa", "time I"),
    # unless the left side is a one-letter fragment ("C" + "Hrist").
    if right_piece[0].isupper() and not (
        len(left_piece) == 1 and left_piece not in {"a", "A", "I"}
    ):
        return False, "capital-new-word"
    # a, i, and o are words when they follow a real word ("to a man",
    # "time I", "confessed a"). After a fragment they finish the word
    # ("to", "Juda", "into", "Alleluia").
    if len(right_piece) == 1 and right_piece.casefold() in {"a", "i", "o"}:
        if _known(lexicon, left_piece) or pair[0] in FUNCTION_WORDS:
            return False, "one-letter-word"
    if len(right_piece) == 1 or not _has_vowel(right_piece):
        return True, "short-or-consonant-tail"
    if len(left_piece) == 1 and left_piece not in {"a", "A", "I"}:
        return True, "single-letter-left"
    # ``a`` / ``A`` / ``I`` plus a fragment of a known word (``A`` + ``ngels``).
    # A rare whole word stays separate (``a`` + ``colt``, ``a`` + ``vesture``):
    # the concatenation is not a lexicon word. Joining whenever the right
    # piece was unknown fused those two, and no other English word in the
    # corpus. Rare names that are real splits are listed in ``JOIN_PAIRS``.
    if left_piece in {"a", "A", "I"}:
        if _known(lexicon, right_piece):
            return False, "article-or-I-word"
        if _known(lexicon, concat):
            return True, "article-or-I-fragment"
        return False, "article-or-I-rare-word"
    if _known(lexicon, concat):
        return True, "concat-is-word"
    if pair[0] in FUNCTION_WORDS:
        return False, "function-word"
    if _known(lexicon, left_piece) and _known(lexicon, right_piece):
        return False, "two-words"
    if not _known(lexicon, left_piece) and not _known(lexicon, right_piece):
        if len(left_piece) <= 3 or len(right_piece) <= 3:
            return True, "unknown-short-fragment"
        return False, "unknown-long-pair"
    if not _known(lexicon, left_piece) and _known(lexicon, right_piece):
        if len(left_piece) <= 3 or len(right_piece) <= 3:
            return True, "unknown-plus-short"
        return False, "unknown-plus-word"
    # Left is a lexicon word and the right piece is not.
    if len(right_piece) <= 3:
        return True, "word-plus-suffix"
    return False, "word-plus-unknown"


def join_emphasis(
    text: str,
    lexicon: frozenset[str],
    stats: Optional[ReformatStats] = None,
    decisions: Optional[list[tuple[str, str, str]]] = None,
) -> str:
    """Merge adjacent same-marker spans, dropping the space only inside a word.

    The scan repeats so ``*a* *b* *c*`` collapses in more than one pass.
    Each pass reduces the number of spans, so it cannot loop.
    """
    current = text
    for _ in range(30):
        changed = False

        def replace(match: re.Match[str]) -> str:
            nonlocal changed
            marker, left, right = match.group(1), match.group(2), match.group(3)
            drop, reason = join_decision(left, right, lexicon)
            changed = True
            if stats is not None:
                if drop:
                    stats.split_word_joins += 1
                else:
                    stats.kept_space_merges += 1
            if decisions is not None:
                decisions.append((_alpha_tail(left), _alpha_head(right), reason))
            space = "" if drop else " "
            return f"{marker}{left}{space}{right}{marker}"

        updated = _SAME_SPAN.sub(replace, current)
        current = updated
        if not changed:
            return current
    raise RuntimeError("Emphasis join did not settle; a span pattern is overlapping itself")


def word_tokens(text: str) -> list[str]:
    """Letter and number tokens, ignoring emphasis markers and punctuation."""
    return _WORD_TOKEN.findall(text.replace("*", ""))


def join_token_delta(left: str, right: str, lexicon: frozenset[str]) -> Optional[tuple[str, str, str]]:
    """Token change caused by dropping a space between two letter pieces.

    Hyphen, apostrophe, and punctuation joins do not merge letter tokens
    (``sabbath-`` + ``day`` is still the tokens ``sabbath`` and ``day``).
    A mid-word join does: ``wate`` + ``rs`` becomes ``waters``.
    """
    drop, _reason = join_decision(left, right, lexicon)
    if not drop:
        return None
    if not left or not right:
        return None
    if not left[-1].isalpha() or not right[0].isalpha():
        return None
    left_piece = _alpha_tail(left)
    right_piece = _alpha_head(right)
    if not left_piece or not right_piece:
        return None
    return left_piece, right_piece, left_piece + right_piece


def _strip_one_space(text: str) -> str:
    if text.startswith(" "):
        return text[1:]
    return text


def _split_leading_bold(line: str) -> tuple[list[str], str]:
    """Split a run of leading ``**token**`` spans from the rest of the line."""
    tokens: list[str] = []
    position = 0
    while True:
        match = _BOLD_TOKEN.match(line, position)
        if match is None:
            break
        tokens.append(match.group(1))
        position = match.end()
        if position < len(line) and line[position] == " " and line.startswith("**", position + 1):
            position += 1
            continue
        break
    return tokens, line[position:]


def _normalize_range(start: str, end: str) -> str:
    return f"{start}–{end}"


def _consume_ver(tokens: Sequence[str], index: int) -> tuple[int, bool]:
    """Consume OCR pieces of the word ``Ver.`` starting at ``index``."""
    folded = ""
    cursor = index
    while cursor < len(tokens):
        piece = tokens[cursor].replace(" ", "").casefold()
        candidate = folded + piece
        if candidate in _VER_TOKENS or "ver.".startswith(candidate):
            folded = candidate
            cursor += 1
            if folded == "ver.":
                return cursor, True
            if folded == "ver" and cursor < len(tokens) and _DIGITS.match(tokens[cursor]):
                return cursor, True
            continue
        break
    return index, False


def _read_reference(tokens: Sequence[str], index: int) -> tuple[str, int]:
    if index >= len(tokens):
        raise ValueError("Verse marker ended before the verse number")
    token = tokens[index]
    range_match = _RANGE.fullmatch(token.replace(" ", ""))
    if range_match:
        return _normalize_range(range_match.group(1), range_match.group(2)), index + 1
    open_match = _OPEN_RANGE.fullmatch(token.replace(" ", ""))
    if open_match:
        if index + 1 >= len(tokens) or not _DIGITS.fullmatch(tokens[index + 1]):
            raise ValueError(f"Open verse range {token!r} is missing its end number")
        return _normalize_range(open_match.group(1), tokens[index + 1]), index + 2
    if _DIGITS.fullmatch(token):
        return token, index + 1
    raise ValueError(f"Expected a verse number or range, found {token!r}")


def _rejoin(tokens: Sequence[str], rest: str) -> str:
    if not tokens:
        return _strip_one_space(rest)
    rebuilt = " ".join(f"**{token}**" for token in tokens)
    if rest.startswith(" ") or rest == "":
        return rebuilt + rest
    return rebuilt + " " + rest


def parse_legacy_prefix(line: str) -> tuple[str, str, list[str]]:
    """Split a legacy entry line into citation, body, and deleted marker tokens.

    The citation is the verse reference that moves into the heading. Deleted
    tokens are OCR marker pieces that are not commentary and do not move:
    ``Ver.`` and its split forms, the terminating ``.``, and a stray digit
    that repeats the anchor's last digit (``**14** **4** **.**``).

    Raises:
        ValueError: the line has no verse number to put in a heading, or a
            ``Ver.`` reference disagrees with the leading verse number.
    """
    stripped = line.rstrip()
    tokens, rest = _split_leading_bold(stripped)
    if not tokens:
        raise ValueError(f"Entry line has no bold prefix: {stripped[:80]!r}")

    deleted: list[str] = []
    index = 0
    anchor: Optional[str] = None
    if _DIGITS.fullmatch(tokens[0]):
        anchor = tokens[0]
        index = 1

    ver_start = index
    index, found_ver = _consume_ver(tokens, index)
    if found_ver:
        deleted.extend(tokens[ver_start:index])
        citation, index = _read_reference(tokens, index)
    elif anchor is None:
        raise ValueError(f"Entry line has no verse number: {stripped[:80]!r}")
    else:
        citation = anchor

    if anchor is not None:
        start = _DIGITS.match(citation)
        if start is None or start.group(0) != anchor:
            raise ValueError(
                f"Verse marker {citation!r} does not start at verse {anchor!r}: {stripped[:80]!r}"
            )
        # ``**35** **Ver.** **35**`` and ``**1** **Ver.** **1–3**`` print the
        # opening number twice. The heading keeps one copy.
        if found_ver:
            deleted.append(anchor)

    def finish(body_tokens: Sequence[str], body_rest: str, citation_text: str) -> tuple[str, str, list[str]]:
        body = _rejoin(body_tokens, body_rest).rstrip()
        return citation_text, body, deleted

    if index >= len(tokens):
        if found_ver and rest.startswith("."):
            deleted.append(".")
            rest = _strip_one_space(rest[1:])
        return finish([], rest, citation)

    token = tokens[index]
    if (
        anchor is not None
        and not found_ver
        and _DIGITS.fullmatch(token)
        and len(token) == 1
        and token == anchor[-1]
        and index + 1 < len(tokens)
        and tokens[index + 1] == "."
    ):
        deleted.append(token)
        deleted.append(".")
        return finish(tokens[index + 2 :], rest, anchor)

    if token in _AMP_C:
        suffix = ", &c." if citation.endswith("&c.") is False else ""
        if not citation.endswith("&c."):
            citation = f"{citation}, &c."
        return finish(tokens[index + 1 :], rest, citation)

    if token == "," and index + 1 < len(tokens) and _DIGITS.fullmatch(tokens[index + 1]):
        end = tokens[index + 1]
        cursor = index + 2
        if cursor < len(tokens) and tokens[cursor] == ".":
            deleted.append(".")
            cursor += 1
        return finish(tokens[cursor:], rest, f"{citation}, {end}")

    if token in {".—", "—", ".-", ".–", "–", "-"} and index + 1 < len(tokens) and _DIGITS.fullmatch(
        tokens[index + 1]
    ):
        end = tokens[index + 1]
        cursor = index + 2
        if cursor < len(tokens) and tokens[cursor] == ".":
            deleted.append(".")
            cursor += 1
        return finish(tokens[cursor:], rest, _normalize_range(citation, end))

    if token in {". &", "&"} and index + 1 < len(tokens) and _DIGITS.fullmatch(tokens[index + 1]):
        end = tokens[index + 1]
        cursor = index + 2
        if cursor < len(tokens) and tokens[cursor] == ".":
            deleted.append(".")
            cursor += 1
        return finish(tokens[cursor:], rest, f"{citation} & {end}")

    fused = re.fullmatch(r"\.\s+(\S.*)", token)
    if fused and not fused.group(1).startswith("&"):
        deleted.append(".")
        body_rest = f"**{fused.group(1)}**" + rest
        return finish(tokens[index + 1 :], body_rest, citation)

    if token == ".":
        deleted.append(".")
        return finish(tokens[index + 1 :], rest, citation)

    if found_ver and token in _AMP_C:
        citation = f"{citation}, &c."
        return finish(tokens[index + 1 :], rest, citation)

    # Unrecognized bold token. Keep it in the body so the words survive.
    return finish(tokens[index:], rest, citation)


def _frontmatter_book(text: str) -> str:
    match = re.search(r"^book:\s*['\"]?(.+?)['\"]?\s*$", text, re.MULTILINE)
    if match is None:
        raise ValueError("Commentary file is missing a book: frontmatter field")
    return match.group(1)


def _split_frontmatter(lines: list[str]) -> tuple[list[str], list[str]]:
    if not lines or lines[0] != "---":
        raise ValueError("Commentary file does not start with YAML frontmatter")
    for index in range(1, len(lines)):
        if lines[index] == "---":
            return lines[: index + 1], lines[index + 1 :]
    raise ValueError("Commentary file is missing the closing frontmatter marker")


def _is_rag(lines: Sequence[str]) -> bool:
    return any(line.startswith("### ") for line in lines)


def _append_entry(blocks: list[str], book: str, entry: Entry) -> None:
    blocks.append(f"### {book} {entry.chapter}:{entry.citation}")
    for paragraph_index, paragraph in enumerate(entry.paragraphs):
        if paragraph_index:
            blocks.append("")
        blocks.append(paragraph.rstrip())
    blocks.append("")


def _render_chapter(book: str, chapter: int, entries: Sequence[Entry]) -> list[str]:
    blocks = [f"## Chapter {chapter}", ""]
    for entry in entries:
        _append_entry(blocks, book, entry)
    blocks.append("---")
    blocks.append("")
    return blocks


def _parse_legacy_chapter(
    chapter: int,
    body_lines: Sequence[str],
    lexicon: frozenset[str],
    stats: ReformatStats,
) -> list[Entry]:
    entries: list[Entry] = []
    for raw_line in body_lines:
        if raw_line.strip() == "" or raw_line.strip() == "---":
            continue
        line = raw_line.rstrip()
        if _LEGACY_ENTRY.match(line):
            citation, body, deleted = parse_legacy_prefix(line)
            if stats is not None:
                stats.deleted_marker_tokens += sum(
                    1 for token in deleted if token not in {".", "v"} or token in _DELETED_MARKER_TOKENS
                )
            entries.append(
                Entry(
                    chapter=chapter,
                    citation=citation,
                    paragraphs=[join_emphasis(body, lexicon, stats)],
                    deleted_tokens=list(deleted),
                )
            )
            stats.entries += 1
            continue
        if not entries:
            raise ValueError(
                f"Chapter {chapter} has text before its first verse entry: {line[:80]!r}"
            )
        stats.continuations += 1
        entries[-1].paragraphs.append(join_emphasis(line, lexicon, stats))
    if not entries:
        raise ValueError(f"Chapter {chapter} has no commentary entries")
    return entries


def _parse_rag_chapter(chapter: int, body_lines: Sequence[str], book: str) -> list[Entry]:
    entries: list[Entry] = []
    current: Optional[Entry] = None
    for raw_line in body_lines:
        line = raw_line.rstrip()
        if line == "" or line == "---":
            continue
        heading = _RAG_HEADING.match(line)
        if heading:
            heading_book, heading_chapter, citation = heading.groups()
            if heading_book != book:
                raise ValueError(
                    f"Heading book {heading_book!r} does not match frontmatter {book!r}"
                )
            if int(heading_chapter) != chapter:
                raise ValueError(
                    f"Heading chapter {heading_chapter} is under ## Chapter {chapter}"
                )
            if current is not None and not any(part.strip() for part in current.paragraphs):
                raise ValueError(f"Heading {line!r} has an empty body")
            current = Entry(chapter=chapter, citation=citation, paragraphs=[])
            entries.append(current)
            continue
        if line.startswith("### "):
            raise ValueError(f"Unparseable commentary heading: {line!r}")
        if current is None:
            raise ValueError(
                f"Chapter {chapter} has text before its first heading: {line[:80]!r}"
            )
        current.paragraphs.append(line)
    if not entries:
        raise ValueError(f"Chapter {chapter} has no commentary headings")
    for entry in entries:
        if not any(part.strip() for part in entry.paragraphs):
            raise ValueError(
                f"### {book} {chapter}:{entry.citation} has an empty body"
            )
    return entries


def reformat_commentary_markdown(
    text: str,
    lexicon: frozenset[str],
    stats: Optional[ReformatStats] = None,
) -> str:
    """Reformat one commentary file. A second call returns the same text.

    Args:
        text: Full markdown file, legacy or already reformatted.
        lexicon: Corpus word set from :func:`build_lexicon`.
        stats: Optional accumulator for joins, entries, and chapters.

    Returns:
        The reformatted markdown, ending with a newline.
    """
    if stats is None:
        stats = ReformatStats()
    newline = "\n"
    if "\r" in text:
        raise ValueError("Commentary file uses carriage returns; expected Unix newlines")
    lines = text.splitlines()
    frontmatter, rest = _split_frontmatter(lines)
    book = _frontmatter_book("\n".join(frontmatter))
    rag = _is_rag(rest)
    output: list[str] = list(frontmatter)
    preamble: list[str] = []
    index = 0
    while index < len(rest) and not _CHAPTER_HEADING.match(rest[index]):
        preamble.append(rest[index])
        index += 1
    if rag:
        output.extend(preamble)
    else:
        output.extend(join_emphasis(line, lexicon, stats) if line else line for line in preamble)

    while index < len(rest):
        heading = _CHAPTER_HEADING.match(rest[index])
        if heading is None:
            if rest[index] == "":
                index += 1
                continue
            raise ValueError(f"Unexpected line outside a chapter: {rest[index][:80]!r}")
        chapter = int(heading.group(1))
        index += 1
        body: list[str] = []
        while index < len(rest) and not _CHAPTER_HEADING.match(rest[index]):
            body.append(rest[index])
            index += 1
        if rag:
            entries = _parse_rag_chapter(chapter, body, book)
            # Join again so a hand-edited junction cannot survive a second pass.
            for entry in entries:
                entry.paragraphs = [join_emphasis(part, lexicon, stats) for part in entry.paragraphs]
        else:
            entries = _parse_legacy_chapter(chapter, body, lexicon, stats)
        stats.chapters += 1
        output.extend(_render_chapter(book, chapter, entries))

    rendered = newline.join(output).rstrip("\n") + newline
    stats.books += 1
    return rendered


def normalized_entry_text(entry: Entry) -> str:
    """Canonical entry text: citation plus paragraphs, trailing space removed."""
    paragraphs = [paragraph.rstrip() for paragraph in entry.paragraphs]
    return entry.citation + "\n" + "\n".join(paragraphs)


def entry_fingerprint(entry: Entry) -> str:
    """SHA-256 of :func:`normalized_entry_text`."""
    return hashlib.sha256(normalized_entry_text(entry).encode("utf-8")).hexdigest()


def iter_entries(text: str, lexicon: frozenset[str]) -> tuple[str, list[Entry]]:
    """Parse entries from a legacy or reformatted file without writing it."""
    reformed = reformat_commentary_markdown(text, lexicon)
    book = _frontmatter_book(reformed)
    lines = reformed.splitlines()
    _front, rest = _split_frontmatter(lines)
    entries: list[Entry] = []
    index = 0
    while index < len(rest):
        heading = _CHAPTER_HEADING.match(rest[index])
        if heading is None:
            index += 1
            continue
        chapter = int(heading.group(1))
        index += 1
        body: list[str] = []
        while index < len(rest) and not _CHAPTER_HEADING.match(rest[index]):
            body.append(rest[index])
            index += 1
        entries.extend(_parse_rag_chapter(chapter, body, book))
    return book, entries


def legacy_entry_records(text: str, lexicon: frozenset[str]) -> tuple[str, list[Entry]]:
    """Parse a legacy file's entries, including the tokens the heading drops."""
    book = _frontmatter_book(text)
    lines = text.splitlines()
    _front, rest = _split_frontmatter(lines)
    entries: list[Entry] = []
    index = 0
    while index < len(rest) and not _CHAPTER_HEADING.match(rest[index]):
        index += 1
    while index < len(rest):
        heading = _CHAPTER_HEADING.match(rest[index])
        if heading is None:
            index += 1
            continue
        chapter = int(heading.group(1))
        index += 1
        body: list[str] = []
        while index < len(rest) and not _CHAPTER_HEADING.match(rest[index]):
            body.append(rest[index])
            index += 1
        entries.extend(_parse_legacy_chapter(chapter, body, lexicon, ReformatStats()))
    return book, entries


def deleted_word_tokens(deleted_tokens: Sequence[str]) -> list[str]:
    """Word tokens removed with the verse marker, not moved into the heading.

    Only ``Ver`` fragments and a one-digit stray OCR marker count. A period
    is not a word. Anything else is a commentary word and must not be deleted.
    """
    words: list[str] = []
    for token in deleted_tokens:
        if token in {".", "—", "–", "-"}:
            continue
        if token in _DELETED_MARKER_TOKENS or token.casefold() in _VER_TOKENS:
            words.extend(word_tokens(token))
            continue
        if _DIGITS.fullmatch(token):
            # A stray OCR digit, or the repeated opening number of a Ver. marker.
            words.append(token)
            continue
        raise ValueError(f"Refusing to delete commentary token {token!r} with the verse marker")
    return words


def apply_join_deltas(counter: Counter[str], text: str, lexicon: frozenset[str]) -> None:
    """Adjust a token counter for mid-word joins inside ``text``.

    The counter must already hold tokens of the pre-join text. Each dropped
    space between letters replaces the two pieces with their concatenation.
    """
    seen: set[tuple[int, int]] = set()

    def replace(match: re.Match[str]) -> str:
        left, right = match.group(2), match.group(3)
        delta = join_token_delta(left, right, lexicon)
        key = (match.start(), match.end())
        if delta is not None and key not in seen:
            seen.add(key)
            left_piece, right_piece, concat = delta
            counter[left_piece] -= 1
            counter[right_piece] -= 1
            counter[concat] += 1
            if counter[left_piece] == 0:
                del counter[left_piece]
            if counter[right_piece] == 0:
                del counter[right_piece]
        drop, _reason = join_decision(left, right, lexicon)
        space = "" if drop else " "
        return f"{match.group(1)}{left}{space}{right}{match.group(1)}"

    current = text
    for _ in range(30):
        updated = _SAME_SPAN.sub(replace, current)
        if updated == current:
            return
        current = updated
    raise RuntimeError("Join-delta scan did not settle")


def iter_join_segments(legacy_text: str) -> Iterator[str]:
    """Yield preamble lines and entry bodies before emphasis is joined.

    Verse-marker spans are omitted. Joining those spans would rewrite
    ``Ver`` fragments that the heading transform deletes instead.
    """
    lines = legacy_text.splitlines()
    _front, rest = _split_frontmatter(lines)
    index = 0
    while index < len(rest) and not _CHAPTER_HEADING.match(rest[index]):
        if rest[index]:
            yield rest[index]
        index += 1
    while index < len(rest):
        if _CHAPTER_HEADING.match(rest[index]) is None:
            index += 1
            continue
        index += 1
        while index < len(rest) and _CHAPTER_HEADING.match(rest[index]) is None:
            line = rest[index].rstrip()
            index += 1
            if line == "" or line == "---":
                continue
            if _LEGACY_ENTRY.match(line):
                _citation, body, _deleted = parse_legacy_prefix(line)
                if body:
                    yield body
            else:
                yield line


def expected_word_counter(legacy_text: str, lexicon: frozenset[str]) -> Counter[str]:
    """Word multiset of the reformatted file, predicted from the legacy file.

    Heading book names and chapter numbers are added. ``Ver`` fragments and
    stray digits are removed. Mid-word joins replace two tokens with one.
    The prediction does not use the reformatted string, so a dropped or
    altered commentary word fails the comparison.
    """
    book, entries = legacy_entry_records(legacy_text, lexicon)
    counter: Counter[str] = Counter(word_tokens(legacy_text))
    for entry in entries:
        for token in deleted_word_tokens(entry.deleted_tokens):
            if counter[token] <= 0:
                raise ValueError(
                    f"Deleted marker token {token!r} more times than it occurs in {book}"
                )
            counter[token] -= 1
            if counter[token] == 0:
                del counter[token]
        counter.update(word_tokens(book))
        counter.update(word_tokens(str(entry.chapter)))
    for segment in iter_join_segments(legacy_text):
        apply_join_deltas(counter, segment, lexicon)
    negative = [token for token, count in counter.items() if count < 0]
    if negative:
        raise ValueError(f"Join accounting went negative in {book}: {negative[:8]}")
    return counter


def counter_digest(counter: Mapping[str, int]) -> str:
    """SHA-256 of a deterministic ``token<TAB>count`` listing."""
    lines = [f"{token}\t{count}" for token, count in sorted(counter.items())]
    payload = "\n".join(lines).encode("utf-8")
    return hashlib.sha256(payload).hexdigest()


def commentary_dir(repo_root: Path) -> Path:
    """Return the Haydock commentary directory under a checkout."""
    return repo_root / "data_final" / "bible_commentary_haydock"


def iter_commentary_files(directory: Path) -> list[Path]:
    files = sorted(directory.glob(COMMENTARY_GLOB))
    if not files:
        raise FileNotFoundError(f"No {COMMENTARY_GLOB} files in {directory}")
    return files


def reformat_directory(
    directory: Path,
    *,
    write: bool = False,
    fingerprint_path: Optional[Path] = None,
) -> ReformatStats:
    """Reformat every commentary file in ``directory``.

    The lexicon is built from the files before any file is rewritten, so a
    rare word in one book is still a word when another book is joined.
    When ``fingerprint_path`` is set, per-entry hashes and the predicted
    word-multiset digest are computed from the legacy text and saved before
    the files are replaced.
    """
    files = iter_commentary_files(directory)
    originals = [(path, path.read_text(encoding="utf-8")) for path in files]
    lexicon = build_lexicon(text for _path, text in originals)
    stats = ReformatStats()
    fingerprint_books: list[dict[str, object]] = []
    rendered: list[tuple[Path, str]] = []
    for path, original in originals:
        file_stats = ReformatStats()
        reformed = reformat_commentary_markdown(original, lexicon, file_stats)
        # A legacy file's stats count the real joins. A second pass adds none.
        if not _is_rag(original.splitlines()):
            stats.books += 1
            stats.chapters += file_stats.chapters
            stats.entries += file_stats.entries
            stats.continuations += file_stats.continuations
            stats.split_word_joins += file_stats.split_word_joins
            stats.kept_space_merges += file_stats.kept_space_merges
            stats.deleted_marker_tokens += file_stats.deleted_marker_tokens
        rendered.append((path, reformed))
        if fingerprint_path is not None:
            if _is_rag(original.splitlines()):
                raise ValueError(f"{path.name} is already reformatted; fingerprint needs the legacy text")
            book, entries = legacy_entry_records(original, lexicon)
            counter = expected_word_counter(original, lexicon)
            normalized_chars = sum(len(normalized_entry_text(entry)) for entry in entries)
            fingerprint_books.append(
                {
                    "file": path.name,
                    "book": book,
                    "chapters": file_stats.chapters,
                    "entries": file_stats.entries,
                    "continuations": file_stats.continuations,
                    "split_word_joins": file_stats.split_word_joins,
                    "word_count": sum(counter.values()),
                    "normalized_chars": normalized_chars,
                    "word_sha256": counter_digest(counter),
                    "entry_sha256": [
                        {
                            "chapter": entry.chapter,
                            "citation": entry.citation,
                            "sha256": entry_fingerprint(entry),
                        }
                        for entry in entries
                    ],
                }
            )
    if fingerprint_path is not None:
        payload = {
            "lexicon_min_count": LEXICON_MIN_COUNT,
            "books": stats.books,
            "chapters": stats.chapters,
            "entries": stats.entries,
            "continuations": stats.continuations,
            "split_word_joins": stats.split_word_joins,
            "kept_space_merges": stats.kept_space_merges,
            "word_count": sum(int(item["word_count"]) for item in fingerprint_books),
            "normalized_chars": sum(int(item["normalized_chars"]) for item in fingerprint_books),
            "files": fingerprint_books,
        }
        fingerprint_path.parent.mkdir(parents=True, exist_ok=True)
        fingerprint_path.write_text(
            json.dumps(payload, ensure_ascii=False, indent=2) + "\n",
            encoding="utf-8",
        )
        logger.info("Wrote fingerprint %s", fingerprint_path)
    if write:
        for path, reformed in rendered:
            path.write_text(reformed, encoding="utf-8")
        logger.info(
            "Reformatted %s books, %s chapters, %s entries, %s split-word joins",
            stats.books,
            stats.chapters,
            stats.entries,
            stats.split_word_joins,
        )
    return stats


def _report_decisions(directory: Path) -> int:
    files = iter_commentary_files(directory)
    originals = [path.read_text(encoding="utf-8") for path in files]
    lexicon = build_lexicon(originals)
    buckets: dict[str, Counter[tuple[str, str]]] = {}
    for original in originals:
        decisions: list[tuple[str, str, str]] = []
        join_emphasis(original, lexicon, decisions=decisions)
        for left, right, reason in decisions:
            buckets.setdefault(reason, Counter())[(left, right)] += 1
    interesting = (
        "unknown-long-pair",
        "keep-phrase",
        "join-pair",
        "article-or-I-word",
        "function-word",
        "unknown-short-fragment",
        "unknown-plus-short",
        "concat-is-word",
        "word-plus-suffix",
    )
    for reason in interesting:
        counter = buckets.get(reason, Counter())
        print(f"\n## {reason} ({sum(counter.values())} junctions, {len(counter)} pairs)")
        for (left, right), count in counter.most_common(80):
            print(f"  {count:4d}  {left}+{right}")
    print("\n## reason totals")
    for reason, counter in sorted(buckets.items()):
        print(f"  {reason}: {sum(counter.values())}")
    return 0


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Reformat the Haydock commentary tree."""
    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--directory",
        type=Path,
        default=None,
        help="Directory of Bible_Book_*_Commentary.md files",
    )
    parser.add_argument(
        "--fingerprint",
        type=Path,
        default=None,
        help="Write the pre-change preservation fingerprint to this path",
    )
    parser.add_argument(
        "--write",
        action="store_true",
        help="Replace the commentary files. Without this flag, nothing is written.",
    )
    parser.add_argument(
        "--report-joins",
        action="store_true",
        help="Print join decisions and do not write files",
    )
    args = parser.parse_args(argv)
    repo_root = Path(__file__).resolve().parents[3]
    directory = args.directory or commentary_dir(repo_root)
    if args.report_joins:
        return _report_decisions(directory)
    stats = reformat_directory(directory, write=args.write, fingerprint_path=args.fingerprint)
    print(
        f"books={stats.books} chapters={stats.chapters} entries={stats.entries} "
        f"continuations={stats.continuations} split_word_joins={stats.split_word_joins} "
        f"kept_space_merges={stats.kept_space_merges}"
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
