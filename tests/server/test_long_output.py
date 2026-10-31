"""Long written pieces: the trigger, the outline, the section calls, the route."""

from __future__ import annotations

import json
import re

import pytest

from openjarvis.server import long_output as lo

# ---------------------------------------------------------------- trigger


@pytest.mark.parametrize(
    "text, tokens",
    [
        ("Write a grant draft of about 8 pages for our NGO.", 6000),
        ("Draft a 10-page report on the project", 7500),
        ("Please write 2,000 words on rural housing.", 3000),
        ("Rédige un dossier de 8 pages pour une ONG.", 6000),
        ("Rédige un rapport de 3 000 mots sur le projet.", 4500),
        ("Écris un texte de 6 à 8 pages sur notre projet.", 6000),
        ("Schrijf een verslag van 5 pagina's.", 3750),
    ],
)
def test_stated_length_in_english_and_french(text, tokens):
    assert lo.stated_tokens(text) == tokens


@pytest.mark.parametrize(
    "text",
    [
        "Write a grant draft for our NGO.",
        "Summarise this 50-page report in five points.",
        "What does page 3 say?",
        "Translate these 8 pages into French.",
        "",
    ],
)
def test_no_stated_length_or_not_a_written_piece(text):
    assert lo.stated_tokens(text) is None


def test_the_length_after_the_verb_counts_not_one_in_the_material():
    t = "Using our 50-page report, write a 5 page summary."
    assert lo.stated_tokens(t) == 3750


def test_wants_threshold_and_off_switch():
    ask = "Write a report of 8 pages."
    assert lo.wants(ask, 3000) == 6000
    assert lo.wants(ask, 6000) is None  # not above
    assert lo.wants("Write a report of 2 pages.", 3000) is None
    assert lo.wants(ask, 0) is None
    assert lo.wants("Write a report.", 3000) is None


# ---------------------------------------------------------------- outline

NUMBERED = """Voici le plan :
1. Contexte - le besoin dans la région
2. **Objectifs** : ce que nous visons
3) Budget — les coûts prévus
"""


def test_parse_numbered_with_dash_colon_and_bold():
    assert lo.parse_outline(NUMBERED, 8, 5) == [
        ("Contexte", "le besoin dans la région"),
        ("Objectifs", "ce que nous visons"),
        ("Budget", "les coûts prévus"),
    ]


def test_parse_bullets_and_markdown_headings():
    got = lo.parse_outline("- Intro: why\n- Method: how\n- Result", 8, 5)
    assert [h for h, _ in got] == ["Intro", "Method", "Result"]
    got = lo.parse_outline("## One\ntext\n## Two\ntext", 8, 5)
    assert [h for h, _ in got] == ["One", "Two"]


def test_parse_ignores_indented_bullets_under_numbered_items_and_caps():
    text = "\n".join(f"{i}. H{i} - d\n   - sub" for i in range(1, 12))
    got = lo.parse_outline(text, 8, 5)
    assert [h for h, _ in got] == [f"H{i}" for i in range(1, 9)]


def test_parse_drops_a_dash_between_number_and_heading():
    # Nemotron wrote "1. - Heading - line" in the live run (2026-10-31).
    text = "1. - Présentation du projet - ce que nous faisons\n2. - Budget - les coûts"
    assert lo.parse_outline(text, 8, 5) == [
        ("Présentation du projet", "ce que nous faisons"),
        ("Budget", "les coûts"),
    ]


def test_parse_falls_back_to_a_fixed_split():
    assert [h for h, _ in lo.parse_outline("I cannot do that.", 8, 5)] == [
        f"Section {i}" for i in range(1, 6)
    ]
    assert len(lo.parse_outline("", 3, 5)) == 3


def test_first_sentences_and_heading_strip():
    assert lo.first_sentences("One here. Two there. " + "x" * 400, 15) == "One here."
    assert lo._strip_heading("Contexte\nBody text.", "Contexte") == "Body text."
    assert lo._strip_heading("Body text.\nMore.", "Contexte") == "Body text.\nMore."


# ---------------------------------------------------------------- model steps

OUTLINE = (
    "1. Contexte - le besoin\n2. Objectifs - la cible\n3. Budget - les coûts\n"
    "4. Calendrier - les dates\n5. Impact - les effets"
)


class Fake:
    """Answers the outline call, then each section with its own marker."""

    def __init__(self, outline=OUTLINE):
        self.outline = outline
        self.calls: list[tuple[str, str, int]] = []

    def __call__(self, system, user, max_tokens):
        self.calls.append((system, user, max_tokens))
        if system.startswith("You plan"):
            return self.outline
        n = int(re.search(r"Write section (\d+) of", user)[1])
        return f"Premiere phrase {n}. Suite du texte {n} " + "x" * 300 + "."


KW = dict(stated=6000, section_tokens=1200, max_sections=8)


def test_steps_order_status_then_text_and_joined_in_order():
    ask = Fake()
    got = list(lo.steps("Rédige 8 pages", ask, **KW))
    kinds = [k for k, _ in got]
    assert got[0] == ("status", "Writing the outline")
    assert [v for k, v in got if k == "status"][1:] == [
        f"Writing section {i} of 5" for i in range(1, 6)
    ]
    assert kinds.count("text") == 5
    assert kinds.index("status", 1) < kinds.index("text")
    text = "".join(v for k, v in got if k == "text")
    heads = [text.index(f"## {h}") for h in ("Contexte", "Objectifs", "Budget")]
    assert heads == sorted(heads)
    assert "Premiere phrase 3." in text
    assert len(ask.calls) == 6  # outline + five sections, no smoothing pass


def test_section_calls_carry_request_outline_and_running_summary():
    ask = Fake()
    lo.write("Rédige 8 pages sur X", ask, **KW)
    outline_call, *sections = ask.calls
    assert outline_call[1] == "Rédige 8 pages sur X" and "exactly 5" in outline_call[0]
    assert all(c[2] == 1200 for c in sections)
    first, third = sections[0][1], sections[2][1]
    assert "Rédige 8 pages sur X" in first and "1. Contexte - le besoin" in first
    assert "Already written" not in first
    assert "Write section 3 of 5 now: «Budget»" in third
    assert "- Contexte: Premiere phrase 1." in third
    assert "- Objectifs: Premiere phrase 2." in third
    assert "Suite du texte" not in third  # only first sentences, not whole sections
    assert "Premiere phrase 3" not in third


def test_unparseable_outline_uses_the_fixed_split():
    ask = Fake(outline="Sorry, no.")
    text = lo.write("Rédige 8 pages", ask, **KW)
    assert text.count("## Section ") == 5


def test_empty_reply_raises_not_a_partial_document():
    def ask(system, user, max_tokens):
        return "   " if "Write section 2" in user else Fake()(system, user, max_tokens)

    with pytest.raises(RuntimeError):
        lo.write("Rédige 8 pages", ask, **KW)


def test_prompts_carry_no_example_outline():
    ask = Fake()
    lo.write("Rédige 8 pages", ask, **KW)
    assert "Heading 1" not in ask.calls[0][0] and "e.g." not in ask.calls[0][0]


# ---------------------------------------------------------------- route

pytest.importorskip("fastapi")

ASK8 = "Rédige un dossier de subvention d'environ 8 pages pour notre ONG."


class FakeEngine:
    engine_id = "fake"

    def __init__(self):
        self.seen: list[list] = []

    def generate(self, messages, *, model, temperature=0.7, max_tokens=1024, **kw):
        self.seen.append(list(messages))
        system, user = messages[0].content, messages[-1].content
        if system.startswith("You plan"):
            return {"content": OUTLINE, "usage": {}}
        if system.startswith("You write one section"):
            n = re.search(r"Write section (\d+) of", user)[1]
            return {"content": f"Texte {n}.", "usage": {}}
        return {"content": "plain answer", "usage": {}}

    async def stream(self, messages, *, model, **kw):
        self.seen.append(list(messages))
        yield "streamed"

    def list_models(self):
        return ["m"]


def _client(**agent):
    from fastapi import FastAPI
    from fastapi.testclient import TestClient

    from openjarvis.core.config import JarvisConfig
    from openjarvis.server.routes import router

    app = FastAPI()
    app.include_router(router)
    cfg = JarvisConfig()
    cfg.agent.context_from_memory = False
    for k, v in agent.items():
        setattr(cfg.agent, k, v)
    app.state.engine = FakeEngine()
    app.state.config = cfg
    return TestClient(app), app.state.engine


def _body(content, **kw):
    return {"model": "m", "messages": [{"role": "user", "content": content}], **kw}


def test_route_defaults_exist():
    from openjarvis.core.config import JarvisConfig

    a = JarvisConfig().agent
    assert (a.long_output_tokens, a.long_output_section_tokens) == (3000, 1200)
    assert a.long_output_max_sections == 8


def test_route_non_streaming_returns_the_joined_document():
    client, engine = _client()
    r = client.post("/v1/chat/completions", json=_body(ASK8))
    assert r.status_code == 200
    text = r.json()["choices"][0]["message"]["content"]
    assert text.startswith("## Contexte\n\nTexte 1.")
    assert text.index("## Budget") < text.index("## Impact")
    assert len(engine.seen) == 6


def test_route_streaming_status_first_then_sections_then_done():
    client, engine = _client()
    r = client.post("/v1/chat/completions", json=_body(ASK8, stream=True))
    frames = [f for f in r.text.split("\n\n") if f]
    assert frames[0] == 'event: status\ndata: {"message": "Writing the outline"}'
    assert frames[1] == 'event: status\ndata: {"message": "Writing section 1 of 5"}'
    assert frames[-1] == "data: [DONE]"
    names = [f.split("\n")[0] for f in frames]
    assert names.count("event: status") == 6
    chunks = [json.loads(f[6:]) for f in frames if f.startswith("data: {")]
    assert chunks[0]["choices"][0]["delta"]["role"] == "assistant"
    assert chunks[-1]["choices"][0]["finish_reason"] == "stop"
    parts = [c["choices"][0]["delta"].get("content") for c in chunks]
    parts = [p for p in parts if p]
    assert len(parts) == 5 and parts[0].startswith("## Contexte")
    # a section is streamed before the next section is asked for
    assert frames.index(
        'event: status\ndata: {"message": "Writing section 2 of 5"}'
    ) > min(i for i, f in enumerate(frames) if f.startswith("data: {"))


def test_route_no_stated_length_is_answered_as_before():
    client, engine = _client()
    r = client.post("/v1/chat/completions", json=_body("Rédige un dossier."))
    assert len(engine.seen) == 1 and "plan" not in engine.seen[0][0].content[:10]
    assert (
        "event:"
        not in client.post(
            "/v1/chat/completions", json=_body("Rédige un dossier.", stream=True)
        ).text
    )
    assert r.status_code == 200


def test_route_below_threshold_and_zero_setting_are_unchanged():
    client, engine = _client()
    client.post("/v1/chat/completions", json=_body("Rédige un texte de 2 pages."))
    assert len(engine.seen) == 1
    client, engine = _client(long_output_tokens=0)
    client.post("/v1/chat/completions", json=_body(ASK8))
    assert len(engine.seen) == 1


def test_route_works_with_long_input_off():
    client, engine = _client(long_input_tokens=0)
    r = client.post("/v1/chat/completions", json=_body(ASK8))
    assert len(engine.seen) == 6 and r.status_code == 200


def test_route_model_failure_is_visible():
    client, engine = _client()

    def boom(*a, **k):
        raise TimeoutError("door down")

    engine.generate = boom
    r = client.post("/v1/chat/completions", json=_body(ASK8))
    assert r.status_code == 502 and "door down" in r.json()["detail"]
    s = client.post("/v1/chat/completions", json=_body(ASK8, stream=True))
    frames = [f for f in s.text.split("\n\n") if f]
    assert frames[1].startswith("event: error") and "door down" in frames[1]
    assert frames[-1] == "data: [DONE]"


def test_route_writes_from_the_notes_of_a_long_pasted_document():
    client, engine = _client(long_input_tokens=2000, long_input_chunk_tokens=1000)
    para = "The programme reached 1,240 families in the northern district. "
    doc = "\n\n".join(f"{i}. {para * 8}" for i in range(60))
    client.post(
        "/v1/chat/completions", json=_body(f"Write a grant draft of 8 pages:\n\n{doc}")
    )
    sec = [c for c in engine.seen if c[0].content.startswith("You write one")]
    assert sec and all(doc[:200] not in c[-1].content for c in sec)
    assert all("<data" in c[-1].content for c in sec)
