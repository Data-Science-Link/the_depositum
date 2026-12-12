"""Issue #50: one verse per line with ``**Book Chapter:Verse**`` prefixes.

The conversion may change only the verse label and the historical Markdown
hard-break spaces. These tests fail if any biblical word is dropped, added,
or modified.
"""

from __future__ import annotations

import hashlib
import json
from pathlib import Path

import pytest

from data_engineering.data_sources.bible_douay_rheims import extract_bible as eb
from data_engineering.data_sources.bible_douay_rheims.reformat_verses import (
    biblical_tokens,
    book_name_from_markdown,
    format_verse_line,
    iter_verse_records,
    parse_verse_line,
    reformat_bible_markdown,
    token_count,
    verse_body_sha256,
    verse_ref_sha256,
)
from data_engineering.data_sources.canonical_books import CATHOLIC_BIBLE_CANON
from data_engineering.scripts.validate_bible_integrity import _parse_markdown_book

REPO_ROOT = Path(__file__).resolve().parents[2]
BIBLE_DIR = REPO_ROOT / "data_final" / "bible_douay_rheims"
FINGERPRINT_PATH = (
    Path(__file__).resolve().parent
    / "fixtures"
    / "douay_rheims_legacy_verse_fingerprints.json"
)

# Legacy lines keep the two trailing spaces that were Markdown hard breaks.
JOHN_20_LEGACY = """---
title: John
---

# John

## Table of Contents

- [Chapter 20](#chapter-20)

---

## Chapter 20

**21** He said therefore to them again: Peace be to you. As the Father hath sent me, I also send you.  
**22** When he had said this, he breathed on them; and he said to them: Receive ye the Holy Ghost.  
"""

JOHN_20_RAG = """---
title: John
---

# John

## Table of Contents

- [Chapter 20](#chapter-20)

---

## Chapter 20

**John 20:21** He said therefore to them again: Peace be to you. As the Father hath sent me, I also send you.
**John 20:22** When he had said this, he breathed on them; and he said to them: Receive ye the Holy Ghost.
"""


def _legacy_book(title: str, chapter: int, verses: list[tuple[int, str]]) -> str:
    """Minimal legacy book. Verse lines include the historical two trailing spaces."""
    lines = [
        "---",
        f"title: {title}",
        "---",
        "",
        f"# {title}",
        "",
        "## Table of Contents",
        "",
        f"- [Chapter {chapter}](#chapter-{chapter})",
        "",
        "---",
        "",
        f"## Chapter {chapter}",
        "",
    ]
    for number, text in verses:
        lines.append(f"**{number}** {text}  ")
    lines.append("")
    lines.append("---")
    lines.append("")
    return "\n".join(lines)


def assert_token_sequences_equal(before: list[str], after: list[str], label: str) -> None:
    """Fail with the first dropped, added, or modified token."""
    if before == after:
        return
    limit = min(len(before), len(after))
    for index in range(limit):
        if before[index] != after[index]:
            raise AssertionError(
                f"{label}: modified word at token {index}: "
                f"{before[index]!r} -> {after[index]!r}"
            )
    if len(before) > len(after):
        raise AssertionError(
            f"{label}: dropped words at token {limit}: {before[limit:limit + 6]!r}"
        )
    raise AssertionError(
        f"{label}: added words at token {limit}: {after[limit:limit + 6]!r}"
    )


def _non_verse_sha256(markdown: str) -> str:
    lines = [line for line in markdown.splitlines() if not line.startswith("**")]
    return hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest()


def _to_legacy_markdown(markdown: str) -> str:
    """Swap RAG prefixes back to ``**N**`` and restore hard-break spaces.

    Verse bodies are copied character for character. This is the inverse layout
    used to compare token sequences before and after the formatter.
    """
    lines = []
    for line in markdown.splitlines():
        parsed = parse_verse_line(line)
        if parsed is None or not line.startswith("**"):
            lines.append(line)
            continue
        lines.append(f"**{parsed.verse}** {parsed.text}  ")
    rendered = "\n".join(lines)
    if markdown.endswith("\n"):
        rendered += "\n"
    return rendered


def test_issue_50_john_20_example_is_exact() -> None:
    converted = reformat_bible_markdown(JOHN_20_LEGACY)
    assert converted == JOHN_20_RAG
    assert "**John 20:21** He said therefore to them again: Peace be to you. " in converted
    assert "**John 20:22** When he had said this, he breathed on them; " in converted
    assert_token_sequences_equal(
        biblical_tokens(JOHN_20_LEGACY),
        biblical_tokens(converted),
        "John 20",
    )
    assert reformat_bible_markdown(converted) == converted


def test_edge_cases_keep_wording_and_real_verse_numbers() -> None:
    cases = {
        "Genesis 1:1": _legacy_book(
            "Genesis",
            1,
            [(1, "In the beginning God created heaven, and earth.")],
        ),
        "1 Samuel 1:1": _legacy_book(
            "1 Samuel",
            1,
            [
                (
                    1,
                    "There was a man of Ramathaimsophim, of Mount Ephraim, "
                    "and his name was Elcana, the son of Jeroham, the son of Eliu, "
                    "the son of Thohu, the son of Suph, an Ephraimite:",
                )
            ],
        ),
        "Song of Solomon 1:1": _legacy_book(
            "Song of Solomon",
            1,
            [(1, "Let him kiss me with the kiss of his mouth: for thy breasts are better than wine,")],
        ),
        "Psalms 115 does not start at verse 1": _legacy_book(
            "Psalms",
            115,
            [
                (10, "I have believed, therefore have I spoken; but I have been humbled exceedingly."),
                (11, "I said in my excess: Every man is a liar."),
            ],
        ),
        "3 John skips verse 10": _legacy_book(
            "3 John",
            1,
            [
                (9, "I had written perhaps to the church: but Diotrephes, who loveth to have the preeminence among them, doth not receive us."),
                (11, "Dearly beloved, follow not that which is evil: but that which is good."),
            ],
        ),
        "John 20:6 ends with a comma": _legacy_book(
            "John",
            20,
            [
                (6, "And when he stooped down, he saw the linen cloths lying,"),
                (7, "And the napkin that had been about his head, not lying with the linen cloths, but apart, wrapped up into one place."),
            ],
        ),
    }
    expected_lines = {
        "Genesis 1:1": "**Genesis 1:1** In the beginning God created heaven, and earth.",
        "1 Samuel 1:1": (
            "**1 Samuel 1:1** There was a man of Ramathaimsophim, of Mount Ephraim, "
            "and his name was Elcana, the son of Jeroham, the son of Eliu, "
            "the son of Thohu, the son of Suph, an Ephraimite:"
        ),
        "Song of Solomon 1:1": (
            "**Song of Solomon 1:1** Let him kiss me with the kiss of his mouth: "
            "for thy breasts are better than wine,"
        ),
        "Psalms 115 does not start at verse 1": "**Psalms 115:10** I have believed, therefore have I spoken; but I have been humbled exceedingly.",
        "3 John skips verse 10": "**3 John 1:11** Dearly beloved, follow not that which is evil: but that which is good.",
        "John 20:6 ends with a comma": "**John 20:6** And when he stooped down, he saw the linen cloths lying,",
    }
    for label, legacy in cases.items():
        converted = reformat_bible_markdown(legacy)
        assert expected_lines[label] in converted.splitlines()
        assert_token_sequences_equal(
            biblical_tokens(legacy),
            biblical_tokens(converted),
            label,
        )
        records = iter_verse_records(converted)
        if label == "Psalms 115 does not start at verse 1":
            assert [(chapter, verse) for chapter, verse, _text in records] == [(115, 10), (115, 11)]
        if label == "3 John skips verse 10":
            assert [verse for _chapter, verse, _text in records] == [9, 11]
        assert reformat_bible_markdown(converted) == converted
        # Headings, frontmatter, and the table of contents stay on the same lines.
        legacy_structure = [line for line in legacy.splitlines() if not line.startswith("**")]
        converted_structure = [line for line in converted.splitlines() if not line.startswith("**")]
        assert converted_structure == legacy_structure


def test_token_guard_fails_on_modified_dropped_and_added_words() -> None:
    original = biblical_tokens(JOHN_20_LEGACY)
    modified = biblical_tokens(JOHN_20_RAG.replace("Peace", "Piece", 1))
    # A mid-verse deletion shifts the following tokens, so the first difference
    # is reported at that index. It must still fail the equality check.
    shifted = biblical_tokens(JOHN_20_RAG.replace("Peace ", "", 1))
    dropped = biblical_tokens(JOHN_20_RAG.replace(" Ghost.", "", 1))
    added = biblical_tokens(JOHN_20_RAG.replace("Ghost.", "Ghost. Amen.", 1))
    with pytest.raises(AssertionError, match="modified word"):
        assert_token_sequences_equal(original, modified, "John 20:21")
    with pytest.raises(AssertionError):
        assert_token_sequences_equal(original, shifted, "John 20:21")
    with pytest.raises(AssertionError, match="dropped words"):
        assert_token_sequences_equal(original, dropped, "John 20:22")
    with pytest.raises(AssertionError, match="added words"):
        assert_token_sequences_equal(original, added, "John 20:22")


@pytest.mark.parametrize("book_name", [book["name"] for book in CATHOLIC_BIBLE_CANON])
def test_every_canonical_book_name_round_trips_in_the_prefix(book_name: str) -> None:
    line = format_verse_line(book_name, 12, 3, "Sample text, with punctuation: kept.")
    parsed = parse_verse_line(line)
    assert parsed is not None
    assert parsed.kind == "rag"
    assert parsed.book == book_name
    assert parsed.chapter == 12
    assert parsed.verse == 3
    assert parsed.text == "Sample text, with punctuation: kept."


def test_reformat_rejects_a_mismatched_prefix_and_a_verse_before_a_chapter() -> None:
    broken_prefix = JOHN_20_RAG.replace("**John 20:21**", "**Jonah 20:21**", 1)
    with pytest.raises(ValueError, match="refusing to rewrite prefix"):
        reformat_bible_markdown(broken_prefix)
    orphan = "---\ntitle: John\n---\n\n# John\n\n**1** In the beginning was the Word.\n"
    with pytest.raises(ValueError, match="before any chapter heading"):
        reformat_bible_markdown(orphan)


def test_write_book_markdown_emits_citation_prefixes(tmp_path: Path) -> None:
    meta = {
        "name": "John",
        "id": "JHN",
        "canonical_position": 50,
        "section": "The Gospels",
    }
    wording = "He said therefore to them again: Peace be to you. As the Father hath sent me, I also send you."
    assert eb.write_book_markdown(meta, [(20, [("21", wording)])], tmp_path) is True
    text = (tmp_path / "Bible_Book_50_John.md").read_text(encoding="utf-8")
    assert f"**John 20:21** {wording}\n" in text
    assert "**21**" not in text
    assert biblical_tokens(text) == wording.split()
    assert book_name_from_markdown(text) == "John"


def test_validator_reads_citation_prefix_and_flags_legacy_labels(tmp_path: Path) -> None:
    rag_path = tmp_path / "Bible_Book_50_John.md"
    rag_path.write_text(JOHN_20_RAG, encoding="utf-8")
    chapters, errors = _parse_markdown_book(rag_path, "John")
    assert errors == []
    assert chapters[20] == [
        (
            21,
            "He said therefore to them again: Peace be to you. As the Father hath sent me, I also send you.",
        ),
        (
            22,
            "When he had said this, he breathed on them; and he said to them: Receive ye the Holy Ghost.",
        ),
    ]
    legacy_path = tmp_path / "legacy.md"
    legacy_path.write_text(JOHN_20_LEGACY, encoding="utf-8")
    legacy_chapters, legacy_errors = _parse_markdown_book(legacy_path, "John")
    assert legacy_chapters[20][0][1].startswith("He said therefore")
    assert legacy_errors
    assert "legacy label" in legacy_errors[0]
    assert "**John 20:21**" in legacy_errors[0]


def _book_path(name: str, position: int) -> Path:
    safe = "".join(char for char in name if char.isalnum() or char in (" ", "-", "_"))
    safe = safe.strip().replace(" ", "_")
    return BIBLE_DIR / f"Bible_Book_{position:02d}_{safe}.md"


def test_full_corpus_preserves_every_word_and_verse() -> None:
    """Compare every book with the pre-reformat fingerprints and with token lists.

    ``body_sha256`` was computed from the legacy files before this change.
    A dropped, added, or modified word, or a moved verse, changes that digest.
    The token lists are also compared with ``==`` on the legacy layout versus
    the citation-prefix layout.
    """
    fingerprint = json.loads(FINGERPRINT_PATH.read_text(encoding="utf-8"))
    by_book = fingerprint["by_book"]
    assert set(by_book) == {book["name"] for book in CATHOLIC_BIBLE_CANON}

    totals = {"books": 0, "chapters": 0, "verses": 0, "tokens": 0}
    for book in CATHOLIC_BIBLE_CANON:
        name = str(book["name"])
        path = _book_path(name, int(book["canonical_position"]))
        rag = path.read_text(encoding="utf-8")
        expected = by_book[name]

        verse_lines = [line for line in rag.splitlines() if line.startswith("**")]
        records = iter_verse_records(rag, name)
        assert len(verse_lines) == len(records) == expected["verses"]
        for line, (chapter, verse, body) in zip(verse_lines, records):
            assert line == format_verse_line(name, chapter, verse, body)
            assert parse_verse_line(line) is not None

        assert verse_body_sha256(records) == expected["body_sha256"]
        assert verse_ref_sha256(records) == expected["refs_sha256"]
        assert token_count(records) == expected["tokens"]
        assert len({chapter for chapter, _verse, _body in records}) == expected["chapters"]
        assert _non_verse_sha256(rag) == expected["non_verse_sha256"]

        legacy = _to_legacy_markdown(rag)
        assert_token_sequences_equal(
            biblical_tokens(legacy, name),
            biblical_tokens(rag, name),
            name,
        )
        assert reformat_bible_markdown(legacy, name) == rag
        assert reformat_bible_markdown(rag, name) == rag

        totals["books"] += 1
        totals["chapters"] += expected["chapters"]
        totals["verses"] += expected["verses"]
        totals["tokens"] += expected["tokens"]

    assert totals == {
        "books": fingerprint["books"],
        "chapters": fingerprint["chapters"],
        "verses": fingerprint["verses"],
        "tokens": fingerprint["tokens"],
    }
    assert totals == {"books": 73, "chapters": 1334, "verses": 35734, "tokens": 888414}


def test_known_numbering_edges_survive_in_the_corpus() -> None:
    psalms = iter_verse_records(
        _book_path("Psalms", 23).read_text(encoding="utf-8"),
        "Psalms",
    )
    psalm_115 = [(verse, body) for chapter, verse, body in psalms if chapter == 115]
    assert psalm_115[0][0] == 10
    assert psalm_115[0][1].startswith("I have believed")

    third_john = iter_verse_records(
        _book_path("3 John", 71).read_text(encoding="utf-8"),
        "3 John",
    )
    third_john_numbers = [verse for _chapter, verse, _body in third_john]
    assert 9 in third_john_numbers
    assert 10 not in third_john_numbers
    assert 11 in third_john_numbers

    exodus = iter_verse_records(
        _book_path("Exodus", 2).read_text(encoding="utf-8"),
        "Exodus",
    )
    exodus_6 = [verse for chapter, verse, _body in exodus if chapter == 6]
    assert exodus_6[0] == 2


def test_full_corpus_detects_a_single_modified_word(tmp_path: Path) -> None:
    """A one-word edit in an otherwise exact book must fail the body fingerprint."""
    fingerprint = json.loads(FINGERPRINT_PATH.read_text(encoding="utf-8"))
    john = _book_path("John", 50).read_text(encoding="utf-8")
    original_records = iter_verse_records(john, "John")
    assert verse_body_sha256(original_records) == fingerprint["by_book"]["John"]["body_sha256"]

    mutated = john.replace(
        "He said therefore to them again: Peace be to you.",
        "He said therefore to them again: Piece be to you.",
        1,
    )
    assert mutated != john
    mutated_records = iter_verse_records(mutated, "John")
    assert verse_body_sha256(mutated_records) != fingerprint["by_book"]["John"]["body_sha256"]
    with pytest.raises(AssertionError, match="modified word"):
        assert_token_sequences_equal(
            biblical_tokens(john, "John"),
            biblical_tokens(mutated, "John"),
            "John",
        )
