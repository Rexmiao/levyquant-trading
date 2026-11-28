"""Every public document exists in English and in Chinese, and each links to the other."""
from pathlib import Path
import re

import pytest

ROOT = Path(__file__).resolve().parents[1]
# Kept on the owner's machine and never published (see .gitignore).
PRIVATE = {"CLAUDE.md", "PROJECT_STATUS.md", "HANDOVER_CODEX.md", "SUPPORT_QUESTIONS.md"}
ENGLISH = sorted(path for folder in (ROOT, ROOT / "docs", ROOT / "hf_space") for path in folder.glob("*.md")
                 if not path.name.endswith(".zh-CN.md") and path.name not in PRIVATE)
LINK = re.compile(r"\]\((?!https?:|#|mailto:)([^)#\s]+)(#[^)]*)?\)")


def cjk(text):
    return len(re.findall(r"[\u4e00-\u9fff]", text))


def test_the_expected_documents_are_all_here():
    assert {path.name for path in ENGLISH} >= {"README.md", "SPEC.md", "AGENTS.md", "ROADMAP.md", "VALIDATION.md",
                                               "AUTH_RESEARCH.md", "GAP_ANALYSIS.md", "DEPLOYMENT.md", "MOOMOO_REST_API.md"}


@pytest.mark.parametrize("english", ENGLISH, ids=lambda path: path.relative_to(ROOT).as_posix())
def test_each_document_has_both_languages_and_they_point_at_each_other(english):
    chinese = english.with_name(english.stem + ".zh-CN.md")
    assert chinese.is_file(), f"missing Chinese version: {chinese.name}"
    en, zh = english.read_text(encoding="utf-8"), chinese.read_text(encoding="utf-8")
    assert f"]({chinese.name})" in "\n".join(en.split("\n")[:25]), "the English file does not link to the Chinese one near the top"
    assert f"]({english.name})" in "\n".join(zh.split("\n")[:8]), "the Chinese file does not link to the English one near the top"
    assert cjk(zh) > 100, "the Chinese file is not in Chinese"
    # Chinese may appear in an English file only as the name of the language switch or as quoted interface text.
    assert cjk(en) < max(60, len(en) // 250), "the English file still holds Chinese text"


@pytest.mark.parametrize("document", sorted(path for folder in (ROOT, ROOT / "docs", ROOT / "hf_space") for path in folder.glob("*.md")
                                             if path.name not in PRIVATE), ids=lambda path: path.relative_to(ROOT).as_posix())
def test_links_between_documents_resolve_and_stay_in_the_same_language(document):
    is_chinese = document.name.endswith(".zh-CN.md")
    text = document.read_text(encoding="utf-8")
    for line_number, line in enumerate(text.split("\n"), 1):
        for target, _anchor in LINK.findall(line):
            path = (document.parent / target).resolve()
            assert path.exists(), f"{document.name}:{line_number} links to a missing file: {target}"
            assert path.name not in PRIVATE and "reference" not in path.parts, f"{document.name}:{line_number} links to an unpublished file"
            if not target.endswith(".md") or line_number <= 25 and (document.stem.replace(".zh-CN", "") in target):
                continue                                   # code, data, or the language switch itself
            assert target.endswith(".zh-CN.md") == is_chinese, f"{document.name}:{line_number} crosses languages: {target}"
