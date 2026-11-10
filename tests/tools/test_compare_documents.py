"""compare_documents: two attached versions, only the differences back."""

from __future__ import annotations

from openjarvis.server import long_input as li
from openjarvis.tools.compare_documents import CompareDocumentsTool

INTRO = "This agreement is made between the Supplier and the Client for the delivery of services."  # noqa: E501
SCOPE = "The Supplier shall deliver the services described in Annex A within the agreed time."  # noqa: E501
PAYMENT_V1 = "Payment is due within thirty days of the invoice date. Late payment bears interest at three percent. Disputes must be raised in writing."  # noqa: E501
PAYMENT_V2 = PAYMENT_V1.replace("three", "five")  # noqa: E501
LIABILITY = "Neither party is liable for indirect damage arising from the performance of this agreement."  # noqa: E501
CONFID = "Each party keeps the other party's information confidential during and after the term."  # noqa: E501
TERM = "This agreement runs for twelve months and renews once unless either party gives notice."  # noqa: E501
LAW = "This agreement is governed by Belgian law and the courts of Brussels have jurisdiction."  # noqa: E501
REMOVED = "The Client may audit the Supplier's premises once a year on ten days notice."
ADDED = "The Supplier shall keep a register of subcontractors and share it on request."
SIGN = "Signed in two copies, one for each party."
NOTICE = "Notices must be sent by registered mail to the address in the preamble."

V1 = "\n\n".join(
    [
        "# Services agreement",
        INTRO,
        "1. Scope",
        SCOPE,
        "2. Payment",
        PAYMENT_V1,
        "3. Liability",
        LIABILITY,
        REMOVED,
        "4. Term",
        TERM,
        "5. Confidentiality",
        CONFID,
        "6. Law",
        LAW,
        NOTICE,
        SIGN,
    ]
)
# Reflowed intro, a changed sentence in payment, the notice paragraph moved
# from the law clause to the term clause, one paragraph removed, one added.
V2 = "\n\n".join(
    [
        "# Services agreement",
        INTRO.replace(" for the", "\nfor the").replace("Client ", "Client\n"),
        "1. Scope",
        SCOPE,
        "2. Payment",
        PAYMENT_V2,
        "3. Liability",
        LIABILITY,
        "4. Term",
        TERM,
        NOTICE,
        ADDED,
        "5. Confidentiality",
        CONFID,
        "6. Law",
        LAW,
        SIGN,
    ]
)


KINDS = {"CHANGED", "REMOVED", "ADDED", "MOVED"}


def _attach(**docs):
    li.ATTACHED.set((list(docs.items()), 100))


def _compare(first="a.docx", second="b.docx"):
    return CompareDocumentsTool().execute(first=first, second=second)


def test_two_versions_give_exactly_the_five_findings():
    _attach(**{"a.docx": V1, "b.docx": V2})
    out = _compare()
    assert out.success
    lines = out.content.splitlines()
    assert lines[0].startswith("Compared a.docx with b.docx: ")
    assert "1 changed, 1 added, 1 removed, 1 moved" in lines[0]
    kinds = [ln.split(" ", 1)[0] for ln in lines if ln.split(" ", 1)[0] in KINDS]
    assert kinds == ["CHANGED", "REMOVED", "MOVED", "ADDED"]
    body = out.content
    # The reflowed intro is unchanged, so never reported.
    assert "agreement is made" not in body
    assert "[-three-]{+five+}" in body
    assert "under 2. Payment" in body
    assert "audit the Supplier" in body and "under 3. Liability" in body
    assert "subcontractors" in body and "under 4. Term" in body
    assert "MOVED from under 6. Law to under 4. Term: Notices" in body


def test_identical_documents_say_so_in_one_line():
    _attach(**{"a.docx": V1, "b.docx": V1.replace("\n\n", "\n\n\n")})
    out = _compare()
    assert out.success and len(out.content.splitlines()) == 1
    assert "identical" in out.content


def test_unknown_name_lists_what_is_attached():
    _attach(**{"a.docx": V1, "b.docx": V2})
    out = _compare(second="c.docx")
    assert not out.success
    assert "'c.docx'" in out.content and "a.docx, b.docx" in out.content
    li.ATTACHED.set(([], 100))
    assert "No document is attached" in _compare().content


def test_output_is_capped_and_says_how_many_findings_were_left_out():
    a = "\n\n".join(f"Paragraph {i} " + "alpha " * 40 for i in range(80))
    b = "\n\n".join(f"Section {i} " + "omega " * 40 for i in range(80))
    _attach(**{"a.docx": a, "b.docx": b})
    out = _compare().content
    assert len(out) <= 6500
    assert "more findings left out" in out
