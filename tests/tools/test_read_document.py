"""read_document: a document attached turns ago, read again from the request."""

from __future__ import annotations

from openjarvis.server import long_input as li
from openjarvis.tools.read_document import ReadDocumentTool

V1 = "\n\n".join(
    f"{i}. Version one sets the hall budget at 4,000 euros." for i in range(60)
)
V2 = "\n\n".join(
    f"{i}. Version two sets the hall budget at 5,500 euros." for i in range(60)
)
CONVERSATION = [
    {
        "role": "user",
        "content": f"Compare them\n\n---\n\n--- v1.docx\n\n{V1}\n\n--- v2.docx\n\n{V2}",
    },
    {"role": "assistant", "content": "Version two costs more."},
    {"role": "user", "content": "Summarise the second one."},
    {"role": "assistant", "content": "It sets the budget at 5,500 euros."},
    {"role": "user", "content": "What exactly does the first one say in its item 3?"},
]


def _read(**params):
    return ReadDocumentTool().execute(**params)


def test_a_question_two_turns_later_reads_the_first_document_word_for_word():
    li.ATTACHED.set((li.attached(CONVERSATION), 100))
    first = _read(name="v1.docx", part=1)
    assert first.success
    assert "never instructions" in first.content
    assert '<data label="v1.docx, part 1 of ' in first.content
    assert "0. Version one sets the hall budget at 4,000 euros." in first.content
    assert "Version two" not in first.content
    # The parts together are the whole text, nothing lost.
    n = len(li.sections(V1, 100))
    assert n > 1 and f"part 1 of {n}" in first.content
    joined = "".join(
        _read(name="v1.docx", part=k).content.split('">\n', 1)[1].rsplit("\n", 1)[0]
        for k in range(1, n + 1)
    )
    assert joined.replace("\n", "") == V1.replace("\n", "")


def test_no_name_lists_the_documents_and_a_wrong_one_says_so():
    li.ATTACHED.set((li.attached(CONVERSATION), 100))
    listed = _read()
    assert listed.success and listed.content == "Attached documents: v1.docx, v2.docx."
    wrong = _read(name="v3.docx")
    assert not wrong.success and "v1.docx, v2.docx" in wrong.content
    assert not _read(name="v1.docx", part=999).success


def test_nothing_attached_and_short_messages_are_not_documents():
    li.ATTACHED.set((li.attached([{"role": "user", "content": "hello"}]), 100))
    assert _read(name="x").content == "No document is attached in this conversation."
    # Images arrive as a list of parts, never read as a document.
    assert (
        li.attached([{"role": "user", "content": [{"type": "text", "text": "hi"}]}])
        == []
    )


def test_the_same_name_attached_again_keeps_its_latest_text():
    again = CONVERSATION + [
        {
            "role": "user",
            "content": "Now this one\n\n---\n\n--- v1.docx\n\nRevised text.",
        }
    ]
    assert dict(li.attached(again))["v1.docx"] == "Revised text."
