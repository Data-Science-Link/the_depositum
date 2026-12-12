"""Preservation tests for the Haydock commentary heading reformat.

The legacy files are hashed before they are rewritten. These tests re-read
the rewritten corpus and require the same entry text and the same word
multiset. A one-word edit is required to fail that comparison.
"""

from __future__ import annotations

import json
from collections import Counter
from pathlib import Path

import pytest

from data_engineering.data_sources.bible_commentary_haydock.extract_commentary import (
    generate_markdown_file,
)
from data_engineering.data_sources.bible_commentary_haydock.reformat_commentary import (
    _SAME_SPAN,
    build_lexicon,
    counter_digest,
    entry_fingerprint,
    expected_word_counter,
    iter_commentary_files,
    iter_entries,
    join_emphasis,
    normalized_entry_text,
    parse_legacy_prefix,
    reformat_commentary_markdown,
    word_tokens,
)

REPO_ROOT = Path(__file__).resolve().parents[2]
COMMENTARY_DIR = REPO_ROOT / "data_final" / "bible_commentary_haydock"
FINGERPRINT_PATH = (
    Path(__file__).parent / "fixtures" / "haydock_commentary_legacy_fingerprints.json"
)

# Explicit lexicon so the examples do not depend on corpus frequency.
LEXICON = frozenset(
    {
        "abideth",
        "angels",
        "bull",
        "christ",
        "confessed",
        "dust",
        "hear",
        "into",
        "john",
        "sealed",
        "servant",
        "sheep",
        "the",
        "waters",
        "were",
        "will",
    }
)


def _legacy(book: str, chapter_bodies: dict[int, str], introduction: str = "") -> str:
    toc = "\n".join(f"- [Chapter {number}](#chapter-{number})" for number in chapter_bodies)
    chapters = []
    for number, body in chapter_bodies.items():
        chapters.append(f"## Chapter {number}\n\n{body.rstrip()}\n\n---\n")
    intro = f"{introduction.rstrip()}\n\n" if introduction else ""
    return (
        "---\n"
        f"title: {book} Commentary\n"
        f"book: {book}\n"
        "canonical_position: 1\n"
        "---\n\n"
        f"# {book} Commentary\n\n"
        f"{intro}"
        "## Table of Contents\n\n"
        f"{toc}\n\n"
        "---\n\n"
        + "\n".join(chapters)
    )


def test_join_rule_splits_words_and_keeps_neighbors() -> None:
    """Mid-word splits join. Separate italic words keep the space."""
    cases = {
        "*Jesus C* *hrist*": "*Jesus Christ*",
        "*wate* *rs*": "*waters*",
        "*A* *ngels*": "*Angels*",
        "*to sedu* *ce*": "*to seduce*",
        "*she* *ep*": "*sheep*",
        "*we* *re sealed*": "*were sealed*",
        "*in* *to*": "*into*",
        "*he* *ar*": "*hear*",
        "*to his servant* *John.*": "*to his servant John.*",
        "*a* *bull*": "*a bull*",
        "*I* *will*": "*I will*",
        "*the* *dust*": "*the dust*",
        "*Father’* *s.*": "*Father’s.*",
        "*the sabbath-* *day*": "*the sabbath-day*",
        "*negata* *.*": "*negata.*",
        "*Faithful* *… and honourable*": "*Faithful … and honourable*",
        "*from this time* *I will not eat*": "*from this time I will not eat*",
        "*To* *a man*": "*To a man*",
        "*And hast confessed* *a good confession*": "*And hast confessed a good confession*",
        "*a* *gain*": "*again*",
        "*A* *men*": "*Amen*",
        "*A* *far*": "*Afar*",
        "*A* *dam*": "*Adam*",
        "*a* *re yours*": "*are yours*",
        "*and a* *colt with her.*": "*and a colt with her.*",
        "*As a* *vesture shalt thou change them*": "*As a vesture shalt thou change them*",
        "*Though I be rude* *in speech*": "*Though I be rude in speech*",
        "**Hebrew** **Psa** **lm**": "**Hebrew Psalm**",
        "**Ve** **r.** **7–8** **.**": "**Ver. 7–8.**",
    }
    for source, expected in cases.items():
        assert join_emphasis(source, LEXICON) == expected


def test_article_joins_a_known_word_and_keeps_a_rare_word() -> None:
    """``a`` fuses a fragment of a lexicon word and stays apart from a rare word.

    ``colt`` and ``vesture`` are real English words below the corpus lexicon
    threshold. ``against`` and ``angels`` are lexicon words split after ``a``.
    ``Achor`` and ``Achinoam`` are reviewed name splits below that threshold.
    """
    lexicon = LEXICON | frozenset({"against", "israel", "in", "ashamed"})
    cases = {
        "*and a* *colt with her.*": "*and a colt with her.*",
        "*As a* *vesture shalt thou change them*": "*As a vesture shalt thou change them*",
        "*Though I be rude* *in speech*": "*Though I be rude in speech*",
        "*a* *gainst*": "*against*",
        "*A* *ngels*": "*Angels*",
        "*I* *srael*": "*Israel*",
        "*a* *shamed*": "*ashamed*",
        "*A* *chor.*": "*Achor.*",
        "*A* *chinoam.*": "*Achinoam.*",
        "*a* *bull*": "*a bull*",
        "*I* *will*": "*I will*",
    }
    for source, expected in cases.items():
        assert join_emphasis(source, lexicon) == expected


def test_audited_false_fusions_stay_split() -> None:
    """The three fusions found by the independent audit of PR #55 stay split."""
    corinthians = (COMMENTARY_DIR / "Bible_Book_54_2_Corinthians_Commentary.md").read_text(
        encoding="utf-8"
    )
    matthew = (COMMENTARY_DIR / "Bible_Book_47_Matthew_Commentary.md").read_text(encoding="utf-8")
    hebrews = (COMMENTARY_DIR / "Bible_Book_65_Hebrews_Commentary.md").read_text(encoding="utf-8")
    joshua = (COMMENTARY_DIR / "Bible_Book_06_Joshua_Commentary.md").read_text(encoding="utf-8")
    samuel = (COMMENTARY_DIR / "Bible_Book_09_1_Samuel_Commentary.md").read_text(encoding="utf-8")
    assert "*Though I be rude in speech*" in corinthians
    assert "rudein" not in corinthians
    assert "*and a colt with her.*" in matthew
    assert "acolt" not in matthew
    assert "*As a vesture shalt thou change them*" in hebrews
    assert "avesture" not in hebrews
    assert "*Achor.*" in joshua
    assert "*Achinoam.*" in samuel


def test_verse_markers_become_citations_without_dropping_words() -> None:
    samples = {
        "**1** **Ver.** **1–3** **.** *The* Apocalypse  ": ("1–3", "*The* Apocalypse", ["Ver.", "1", "."]),
        "**14** **4** **.** *White in the blood*  ": ("14", "*White in the blood*", ["4", "."]),
        "**3** **Ve** **r.** **3** **.** *In the beginning.*  ": (
            "3",
            "*In the beginning.*",
            ["Ve", "r.", "3", "."],
        ),
        "**20** **. &c.** *body*  ": ("20, &c.", "*body*", []),
        "**1** **, &c.** *body*  ": ("1, &c.", "*body*", []),
        "**6** **Ver.** **6–7** **, &c.** *body*  ": ("6–7, &c.", "*body*", ["Ver.", "6"]),
        "**13** **,** **14** **.** *The cloud.*  ": ("13, 14", "*The cloud.*", ["."]),
        "**10** **.—** **11** **.** *Hath bid*  ": ("10–11", "*Hath bid*", ["."]),
        "**25** **. &** **26** **.** Agree  ": ("25 & 26", "Agree", ["."]),
        "**1** **Ver.** **1–7**. *To the Angel*  ": ("1–7", "*To the Angel*", ["Ver.", "1", "."]),
        "**40** **Ver.** **40–** **41** **.** *body*  ": ("40–41", "*body*", ["Ver.", "40", "."]),
        "**Ver** **16** **.** *Between*  ": ("16", "*Between*", ["Ver", "."]),
        "**8** **. Desired.** Jacob styles  ": ("8", "**Desired.** Jacob styles", ["."]),
        "**20** **. Princes.** Cleomenes  ": ("20", "**Princes.** Cleomenes", ["."]),
        "**16** **. Lucius,** Calvus  ": ("16", "**Lucius,** Calvus", ["."]),
    }
    for line, (citation, body, deleted) in samples.items():
        got_citation, got_body, got_deleted = parse_legacy_prefix(line)
        assert got_citation == citation
        assert got_body == body
        assert got_deleted == deleted


def test_revelation_layout_and_split_words() -> None:
    legacy = _legacy(
        "Revelation",
        {
            1: (
                "**1** **Ver.** **1–3** **.** *The* Apocalypse of *Jesus C* *hrist*, "
                "which God gave *to his servant* *John.* *wate* *rs* *A* *ngels*  \n"
                "**4** **Ver.** **4–6** **.** *John to the seven* churches.  \n"
            ),
            7: "**14** **4** **.** *White in the blood of the Lamb.*  \n",
        },
        introduction="The *sacramen* *ta* of the Church.",
    )
    reformed = reformat_commentary_markdown(legacy, LEXICON)
    assert "### Revelation 1:1–3\n*The* Apocalypse of *Jesus Christ*" in reformed
    assert "servant John." in reformed
    assert "waters" in reformed
    assert "Angels" in reformed
    assert "*wate*" not in reformed
    assert "### Revelation 1:4–6\n*John to the seven* churches." in reformed
    assert "### Revelation 7:14\n*White in the blood of the Lamb.*" in reformed
    assert "*sacramenta*" in reformed
    assert "*Jesus C*" not in reformed
    assert "**14** **4**" not in reformed
    assert "  \n" not in reformed
    assert "\n\n### Revelation 1:4–6\n" in reformed
    assert reformed == reformat_commentary_markdown(reformed, LEXICON)
    assert _SAME_SPAN.search(reformed) is None


def test_numbered_and_multiword_books_and_continuations() -> None:
    samuel = _legacy(
        "1 Samuel",
        {1: "**3** **Ve** **r.** **3** **.** *In the beginning.*  \n"},
    )
    song = _legacy(
        "Song of Solomon",
        {2: "**1** *I am the flower* of the field.  \n"},
    )
    kings = _legacy(
        "1 Kings",
        {10: "**29** *And a chariot of four horses.*  \n—Par. reads the rest of the note.\n"},
    )
    assert "### 1 Samuel 1:3\n*In the beginning.*" in reformat_commentary_markdown(samuel, LEXICON)
    assert "### Song of Solomon 2:1\n*I am the flower* of the field." in reformat_commentary_markdown(
        song, LEXICON
    )
    reformed = reformat_commentary_markdown(kings, LEXICON)
    assert "### 1 Kings 10:29\n*And a chariot of four horses.*\n\n—Par. reads the rest of the note.\n" in reformed


def test_one_word_change_fails_the_preservation_proof() -> None:
    legacy = _legacy(
        "Revelation",
        {1: "**1** *The* Apocalypse of *Jesus C* *hrist* came.  \n"},
    )
    expected = expected_word_counter(legacy, LEXICON)
    reformed = reformat_commentary_markdown(legacy, LEXICON)
    assert Counter(word_tokens(reformed)) == expected
    _book, entries = iter_entries(reformed, LEXICON)
    original = entry_fingerprint(entries[0])

    mutated = reformed.replace("Apocalypse", "ApocalypseX", 1)
    assert Counter(word_tokens(mutated)) != expected
    _book, mutated_entries = iter_entries(mutated, LEXICON)
    assert entry_fingerprint(mutated_entries[0]) != original
    assert "ApocalypseX" in normalized_entry_text(mutated_entries[0])


def test_extractor_emits_reformatted_headings(tmp_path: Path) -> None:
    rendered = generate_markdown_file(
        "Revelation",
        {1: [{"verse": 1, "commentary": "The *Jesus C* *hrist* of the Apocalypse."}]},
        None,
        tmp_path,
    )
    assert rendered is not None
    _path, legacy = rendered
    assert legacy.startswith("---\n")
    assert "**1** The *Jesus C* *hrist*" in legacy
    lexicon = build_lexicon([legacy]) | LEXICON
    reformed = reformat_commentary_markdown(legacy, lexicon)
    assert "### Revelation 1:1\nThe *Jesus Christ* of the Apocalypse." in reformed
    assert not (tmp_path / "Bible_Book_73_Revelation_Commentary.md").exists()


def _load_fingerprint() -> dict:
    return json.loads(FINGERPRINT_PATH.read_text(encoding="utf-8"))


def test_full_corpus_preserves_every_word_and_entry() -> None:
    fingerprint = _load_fingerprint()
    files = iter_commentary_files(COMMENTARY_DIR)
    assert len(files) == fingerprint["books"] == 73
    lexicon = build_lexicon(path.read_text(encoding="utf-8") for path in files)
    books = 0
    chapters = 0
    entries = 0
    words = 0
    normalized_chars = 0
    for path, record in zip(files, fingerprint["files"]):
        text = path.read_text(encoding="utf-8")
        assert path.name == record["file"]
        assert _SAME_SPAN.search(text) is None
        assert "  \n" not in text
        book, parsed = iter_entries(text, lexicon)
        assert book == record["book"]
        assert len(parsed) == record["entries"]
        assert counter_digest(Counter(word_tokens(text))) == record["word_sha256"]
        for entry, stored in zip(parsed, record["entry_sha256"]):
            assert entry.chapter == stored["chapter"]
            assert entry.citation == stored["citation"]
            assert entry_fingerprint(entry) == stored["sha256"]
            assert entry.paragraphs and entry.paragraphs[0].strip()
        books += 1
        chapters += record["chapters"]
        entries += record["entries"]
        words += record["word_count"]
        normalized_chars += record["normalized_chars"]
        # Second pass changes nothing.
        assert reformat_commentary_markdown(text, lexicon) == text
    assert books == 73
    assert chapters == fingerprint["chapters"] == 1334
    assert entries == fingerprint["entries"] == 20775
    assert words == fingerprint["word_count"]
    assert normalized_chars == fingerprint["normalized_chars"]
    assert fingerprint["continuations"] == 3
    assert fingerprint["split_word_joins"] > 0


def test_corpus_examples_from_revelation_samuel_and_song() -> None:
    revelation = (
        COMMENTARY_DIR / "Bible_Book_73_Revelation_Commentary.md"
    ).read_text(encoding="utf-8")
    samuel = (COMMENTARY_DIR / "Bible_Book_09_1_Samuel_Commentary.md").read_text(encoding="utf-8")
    song = (COMMENTARY_DIR / "Bible_Book_26_Song_of_Solomon_Commentary.md").read_text(encoding="utf-8")
    matthew = (COMMENTARY_DIR / "Bible_Book_47_Matthew_Commentary.md").read_text(encoding="utf-8")
    assert "### Revelation 1:1–3\n" in revelation
    assert "### Revelation 1:4–6\n" in revelation
    assert "### Revelation 7:14\n" in revelation
    assert "Jesus Christ" in revelation
    assert "*to his servant John.*" in revelation
    assert "*the time is at hand.*" in revelation
    assert "many waters" in revelation
    assert "*Angels*" in revelation
    assert "*to seduce*" in revelation
    assert "*Jesus C*" not in revelation
    assert "*wate*" not in revelation
    assert "*A* *ngels*" not in revelation
    assert "*to sedu*" not in revelation
    assert "**14** **4** **.**" not in revelation
    assert "### 1 Samuel " in samuel
    assert "**Ve** **r.**" not in samuel
    assert "### Song of Solomon " in song
    assert "### Matthew 5:25 & 26\n" in matthew


def test_corpus_has_no_orphaned_or_broken_headings() -> None:
    files = iter_commentary_files(COMMENTARY_DIR)
    for path in files:
        lines = path.read_text(encoding="utf-8").splitlines()
        book = None
        for line in lines:
            if line.startswith("book: "):
                book = line.split("book: ", 1)[1].strip()
        assert book
        chapter = None
        expect_body = False
        for line in lines:
            if line.startswith("## Chapter "):
                chapter = int(line.split()[-1])
                expect_body = False
                continue
            if line.startswith("### "):
                assert chapter is not None
                prefix = f"### {book} {chapter}:"
                assert line.startswith(prefix), line
                citation = line[len(prefix) :]
                assert citation
                assert not expect_body, f"empty heading before {line}"
                expect_body = True
                continue
            if expect_body and line.strip():
                expect_body = False
        assert not expect_body
