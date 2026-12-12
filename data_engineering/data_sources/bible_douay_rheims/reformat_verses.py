#!/usr/bin/env python3
"""Reformat Douay-Rheims Markdown to one verse per line with citation prefixes.

Issue #50: each verse line carries an explicit ``**Book Chapter:Verse**`` prefix
so RAG chunking keeps a citation anchor on the verse itself.

The biblical wording is copied unchanged. The only edits are the verse label
(``**N**`` becomes ``**Book Chapter:Verse**``) and removal of the two trailing
spaces that marked a Markdown hard line break.

Running the conversion on an already converted file is a no-op.
"""

from __future__ import annotations

import argparse
import hashlib
import logging
import re
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, List, Optional, Sequence, Tuple

logger = logging.getLogger(__name__)

CHAPTER_HEADING_RE = re.compile(r"^## Chapter (\d+)\s*$")
# ``**John 20:21** verse text`` — book names may contain spaces and digits.
RAG_VERSE_RE = re.compile(
    r"^\*\*(?P<book>.+?)\s+(?P<chapter>\d+):(?P<verse>\d+)\*\*\s+(?P<text>.*?)\s*$"
)
# Historical extractor output: ``**21** verse text``.
LEGACY_VERSE_RE = re.compile(r"^\*\*(?P<verse>\d+)\*\*\s+(?P<text>.*?)\s*$")
FRONTMATTER_TITLE_RE = re.compile(r"^title: (.+)$")
H1_RE = re.compile(r"^# (.+)$")

VerseRecord = Tuple[int, int, str]


@dataclass(frozen=True)
class ParsedVerseLine:
    """One verse line, either legacy ``**N**`` or RAG ``**Book C:V**``."""

    kind: str
    verse: int
    text: str
    book: Optional[str] = None
    chapter: Optional[int] = None


def format_verse_line(book_name: str, chapter: int, verse: int, text: str) -> str:
    """Return one RAG verse line. ``text`` is written exactly as given.

    Args:
        book_name: Canonical book title, for example ``John`` or ``1 Samuel``.
        chapter: Chapter number from the ``## Chapter N`` heading.
        verse: Verse number already present on the source line.
        text: Biblical verse wording, with no label and no layout suffix.

    Returns:
        A single line ``**{book_name} {chapter}:{verse}** {text}``.
    """
    if not isinstance(book_name, str) or not book_name.strip():
        raise ValueError("book_name is required for a verse prefix")
    if book_name != book_name.strip():
        raise ValueError(f"book_name must not have surrounding whitespace: {book_name!r}")
    if chapter < 1:
        raise ValueError(f"chapter must be >= 1, got {chapter}")
    if verse < 1:
        raise ValueError(f"verse must be >= 1, got {verse}")
    return f"**{book_name} {chapter}:{verse}** {text}"


def parse_verse_line(line: str) -> Optional[ParsedVerseLine]:
    """Parse a verse line. Return None when ``line`` is not a verse.

    Trailing whitespace is ignored so the historical hard-break spaces are not
    treated as part of the verse. Leading whitespace is not stripped: verse
    lines in this corpus start at column 0.
    """
    candidate = line.rstrip()
    rag = RAG_VERSE_RE.match(candidate)
    if rag:
        return ParsedVerseLine(
            kind="rag",
            book=rag.group("book"),
            chapter=int(rag.group("chapter")),
            verse=int(rag.group("verse")),
            text=rag.group("text"),
        )
    legacy = LEGACY_VERSE_RE.match(candidate)
    if legacy:
        return ParsedVerseLine(
            kind="legacy",
            verse=int(legacy.group("verse")),
            text=legacy.group("text"),
        )
    return None


def book_name_from_markdown(markdown: str) -> str:
    """Read the book title from YAML frontmatter and require the H1 to match."""
    if not markdown.startswith("---\n"):
        raise ValueError("Bible markdown is missing YAML frontmatter")
    end = markdown.find("\n---\n", 4)
    if end < 0:
        raise ValueError("Bible markdown frontmatter is not closed")
    title: Optional[str] = None
    for line in markdown[4:end].splitlines():
        match = FRONTMATTER_TITLE_RE.match(line)
        if match:
            title = match.group(1).strip()
            break
    if not title:
        raise ValueError("Bible markdown frontmatter has no title")
    rest = markdown[end + len("\n---\n"):]
    h1: Optional[str] = None
    for line in rest.splitlines():
        match = H1_RE.match(line)
        if match:
            h1 = match.group(1).strip()
            break
    if h1 is None:
        raise ValueError(f"Bible markdown for {title} has no H1 heading")
    if h1 != title:
        raise ValueError(f"Frontmatter title {title!r} does not match H1 {h1!r}")
    return title


def iter_verse_records(markdown: str, book_name: Optional[str] = None) -> List[VerseRecord]:
    """Return ``(chapter, verse, exact body)`` in file order.

    The body is the biblical sentence only. Legacy labels and RAG prefixes are
    not included. When ``book_name`` is set, a RAG prefix that names a different
    book or chapter is rejected.

    Args:
        markdown: Full book file.
        book_name: Expected canonical title. When omitted, the frontmatter title
            is used for RAG prefix checks.

    Returns:
        Verse records in the order they appear.
    """
    expected = book_name if book_name is not None else book_name_from_markdown(markdown)
    records: List[VerseRecord] = []
    current_chapter: Optional[int] = None
    for line in markdown.splitlines():
        heading = CHAPTER_HEADING_RE.match(line.strip())
        if heading:
            current_chapter = int(heading.group(1))
            continue
        if not line.lstrip().startswith("**"):
            continue
        parsed = parse_verse_line(line)
        if parsed is None:
            raise ValueError(f"Unparsed bold line in {expected}: {line!r}")
        if current_chapter is None:
            raise ValueError(
                f"Verse {parsed.verse} in {expected} appears before any chapter heading"
            )
        if parsed.kind == "rag":
            if parsed.book != expected or parsed.chapter != current_chapter:
                raise ValueError(
                    f"{expected} chapter {current_chapter}: prefix "
                    f"**{parsed.book} {parsed.chapter}:{parsed.verse}** does not match "
                    f"the heading"
                )
        records.append((current_chapter, parsed.verse, parsed.text))
    if not records:
        raise ValueError(f"No verses found in {expected}")
    return records


def biblical_tokens(markdown: str, book_name: Optional[str] = None) -> List[str]:
    """Whitespace tokens of biblical verse text, in order, labels removed.

    Layout (headings, frontmatter, rules, blank lines, labels, and hard-break
    spaces) is ignored. Tokens keep their original punctuation.
    """
    tokens: List[str] = []
    for _chapter, _verse, body in iter_verse_records(markdown, book_name=book_name):
        tokens.extend(body.split())
    return tokens


def verse_body_sha256(records: Sequence[VerseRecord]) -> str:
    """SHA-256 of ``chapter:verse:body`` lines. Any wording change alters it."""
    payload = "\n".join(f"{chapter}:{verse}:{body}" for chapter, verse, body in records)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def verse_ref_sha256(records: Sequence[VerseRecord]) -> str:
    """SHA-256 of ``chapter:verse`` inventory. A dropped verse alters it."""
    payload = "\n".join(f"{chapter}:{verse}" for chapter, verse, _body in records)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def token_count(records: Sequence[VerseRecord]) -> int:
    """Count whitespace-separated biblical tokens across ``records``."""
    return sum(len(body.split()) for _chapter, _verse, body in records)


def reformat_bible_markdown(markdown: str, book_name: Optional[str] = None) -> str:
    """Convert legacy verse labels to ``**Book Chapter:Verse**`` lines.

    Non-verse lines are copied unchanged. Verse wording is copied unchanged.
    Already converted files are returned unchanged aside from trailing spaces on
    verse lines, which are not part of the wording.

    Args:
        markdown: Full contents of one ``Bible_Book_*.md`` file.
        book_name: Override the frontmatter title. Used by the extractor when
            the title is already known.

    Returns:
        Reformatted Markdown using ``\\n`` line endings.
    """
    expected = book_name if book_name is not None else book_name_from_markdown(markdown)
    if book_name is not None:
        titled = book_name_from_markdown(markdown)
        if titled != book_name:
            raise ValueError(
                f"book_name {book_name!r} does not match frontmatter title {titled!r}"
            )

    current_chapter: Optional[int] = None
    verse_count = 0
    output: List[str] = []
    for line in markdown.splitlines():
        heading = CHAPTER_HEADING_RE.match(line.strip())
        if heading:
            current_chapter = int(heading.group(1))
            output.append(line)
            continue
        if not line.startswith("**"):
            output.append(line)
            continue
        parsed = parse_verse_line(line)
        if parsed is None:
            raise ValueError(f"Unparsed bold line in {expected}: {line!r}")
        if current_chapter is None:
            raise ValueError(
                f"Verse {parsed.verse} in {expected} appears before any chapter heading"
            )
        if parsed.kind == "rag" and (
            parsed.book != expected or parsed.chapter != current_chapter
        ):
            raise ValueError(
                f"{expected} chapter {current_chapter}: refusing to rewrite prefix "
                f"**{parsed.book} {parsed.chapter}:{parsed.verse}**"
            )
        output.append(
            format_verse_line(expected, current_chapter, parsed.verse, parsed.text)
        )
        verse_count += 1

    if verse_count == 0:
        raise ValueError(f"No verses found while reformatting {expected}")

    rendered = "\n".join(output)
    if markdown.endswith("\n"):
        rendered += "\n"
    return rendered


def reformat_bible_file(path: Path) -> bool:
    """Rewrite ``path`` in place. Return True when the bytes changed.

    Raises:
        OSError: When the file cannot be read or written.
        ValueError: When the file is not a well-formed Bible book.
    """
    original = path.read_text(encoding="utf-8")
    updated = reformat_bible_markdown(original)
    if updated == original:
        return False
    path.write_text(updated, encoding="utf-8")
    return True


def iter_bible_markdown_files(directory: Path) -> Iterable[Path]:
    """Yield ``Bible_Book_*.md`` paths in filename order."""
    return sorted(directory.glob("Bible_Book_*.md"))


def reformat_bible_directory(directory: Path) -> dict:
    """Reformat every Bible book file in ``directory``.

    Returns:
        Counts of files seen, files whose bytes changed, and verses written.
    """
    if not directory.is_dir():
        raise ValueError(f"Bible directory not found: {directory}")
    files = list(iter_bible_markdown_files(directory))
    if len(files) != 73:
        raise ValueError(f"Expected 73 Bible markdown files in {directory}, found {len(files)}")

    changed = 0
    verses = 0
    for path in files:
        original = path.read_text(encoding="utf-8")
        updated = reformat_bible_markdown(original)
        verses += len(iter_verse_records(updated))
        if updated != original:
            path.write_text(updated, encoding="utf-8")
            changed += 1
            logger.info("Reformatted %s", path.name)
        else:
            logger.info("Unchanged %s", path.name)
    summary = {"files": len(files), "changed": changed, "verses": verses}
    logger.info(
        "Bible verse reformat complete: files=%s changed=%s verses=%s",
        summary["files"],
        summary["changed"],
        summary["verses"],
    )
    return summary


def main(argv: Optional[Sequence[str]] = None) -> int:
    """Reformat Douay-Rheims Markdown files in place."""
    parser = argparse.ArgumentParser(
        description=(
            "Reformat Douay-Rheims Bible Markdown to one verse per line with "
            "**Book Chapter:Verse** prefixes (issue #50)."
        )
    )
    parser.add_argument(
        "--input",
        type=Path,
        default=Path("data_final/bible_douay_rheims"),
        help="Directory of Bible_Book_*.md files",
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Exit 1 if any file is not already in the RAG verse format",
    )
    args = parser.parse_args(argv)

    logging.basicConfig(level=logging.INFO, format="%(levelname)s %(message)s")
    try:
        if args.check:
            files = list(iter_bible_markdown_files(args.input))
            dirty = []
            for path in files:
                original = path.read_text(encoding="utf-8")
                updated = reformat_bible_markdown(original)
                if updated != original:
                    dirty.append(path.name)
            if dirty:
                logger.error("Not in RAG verse format: %s", ", ".join(dirty))
                return 1
            logger.info("All %s Bible files are in RAG verse format", len(files))
            return 0
        reformat_bible_directory(args.input)
    except (OSError, ValueError) as exc:
        logger.error("Bible verse reformat failed: %s", exc, exc_info=True)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
