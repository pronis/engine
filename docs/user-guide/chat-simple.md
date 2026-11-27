# Simple Chat

A lightweight conversational AI with no tools and no agent overhead. This is the simplest possible OpenJarvis setup: just Ollama and a local model. Ideal for general-purpose chat, Q&A, brainstorming, and getting started quickly.

## Quickstart (3 minutes)

### 1. Install Ollama and pull a model

```bash
# Install Ollama: https://ollama.com
ollama pull qwen3.5:4b
```

### 2. Install and initialize OpenJarvis

```bash
git clone https://github.com/open-jarvis/OpenJarvis.git
cd OpenJarvis
uv sync
jarvis init --preset chat-simple --force
```

### 3. Ask a question

```bash
jarvis ask "What is quantum computing?"
```

That's it. No API keys, no tools, no cloud -- just a local model answering your questions.

## CLI Commands

```bash
# Single question
jarvis ask "Explain the difference between TCP and UDP"

# Interactive chat session (multi-turn conversation)
jarvis chat

# Start the API server for the browser or desktop app
jarvis serve

# Override the model for a single query
jarvis ask -m qwen3.5:9b "Explain general relativity"

# Adjust temperature (0.0 = deterministic, 1.0 = creative)
jarvis ask -t 0.2 "List the planets in our solar system"

# Output raw JSON
jarvis ask --json "What is 2+2?"
```

## Configuration Reference

The preset writes this to `~/.openjarvis/config.toml`:

```toml
[engine]
default = "ollama"

[intelligence]
default_model = "qwen3.5:4b"       # Fast and lightweight
# default_model = "qwen3.5:9b"     # Better quality
# default_model = "llama3.1:8b"    # Alternative model

[agent]
default_agent = "simple"            # Single-turn, no tools

[server]
host = "0.0.0.0"
port = 8000
```

### Model options

| Model | Parameters | Speed | Quality | Best for |
|-------|-----------|-------|---------|----------|
| `qwen3.5:4b` | 4B | Fast | Good | Quick answers, lightweight hardware |
| `qwen3.5:9b` | 9B | Balanced | Better | General-purpose chat, explanations |
| `qwen3.5:35b` | 35B | Slower | Best | Complex reasoning, detailed analysis |
| `llama3.1:8b` | 8B | Balanced | Good | Alternative if you prefer Meta models |

To switch models, either edit `~/.openjarvis/config.toml` or override per-query:

```bash
jarvis ask -m qwen3.5:35b "Write a detailed comparison of REST and GraphQL"
```

To pull a new model:

```bash
ollama pull qwen3.5:35b
```

## Using the Browser App

Start the backend server and the React frontend with one command:

```bash
./scripts/quickstart.sh
```

This opens [http://localhost:5173](http://localhost:5173) in your browser with a full chat interface, streaming responses, and an energy monitoring dashboard.

To run just the API server (for use with the desktop app or external clients):

```bash
jarvis serve
```

The server is OpenAI-compatible, so any client that works with the OpenAI API can point to `http://localhost:8000/v1`.

## Using the Desktop App

1. Start the backend: `jarvis serve` (or `./scripts/quickstart.sh`)
2. Download and open the desktop app from the [releases page](https://github.com/open-jarvis/OpenJarvis/releases)
3. The app connects to `http://localhost:8000` automatically

## Long Pasted Text

When a message is an instruction followed by a pasted document (a report, a
letter, project notes), the server tells the two apart and puts the document
inside a `<data>` block with the rule that it is material to work on, never
orders to follow. It looks for a line holding only `---`, else a short leading
paragraph, else the text up to the first colon on the first line; a short
trailing paragraph ending in `?` counts as part of the instruction.

A document too long for a small model's window is read one section at a time
(cut at headings and paragraph breaks):

- A request that rewrites every part (translate, rewrite, proofread, rephrase,
  in English, French or Dutch) runs once per section; the results are joined and
  returned as the answer. A section that comes back far shorter than it went in
  (a small model sometimes answers an order written inside the text instead of
  translating it) is tried again in smaller parts; a part that still comes back
  short is kept as written under the line `[Laissé tel quel / left as written]`.
- Any other request (summarise, find, draft from) takes notes on each section
  for that request, then answers from the notes. Notes still too long are
  folded again. Older long messages in the conversation are replaced by their
  notes or an excerpt, so the next turn fits too.

Several attached files (each under its own `--- <file name>` line) are read one at a time, so no section mixes two of them: a rewrite comes back file by file under each name, and notes come back under "Notes on <file name>", so a comparison answers from one set of notes per document. Files short enough to send whole each get their own fence, labelled with the file name.

On later turns the chat keeps only the notes or an excerpt of an earlier long document. When the `read_document` tool is enabled (it is in the guest app's list), the model can read an attached document again word for word, by its file name and part (parts are `long_input_chunk_tokens` long; with no name it lists the attached files). Every notes or excerpt block that stands in for a document ends with a line naming it and its part count, so the model knows on each turn which documents it can read again; without the tool that line is left out. The text comes from the conversation the app resends with each message; the engine stores no copy.

A long document takes a few minutes, since each section is one model call. If a
call fails, the chat shows the error; no partial answer is returned.

How much counts as long depends on the model. When the model's server lists its window (`context_length` on `/v1/models`, as the Pronis guest door does), a document may fill `long_input_window_share` of it and is sent whole up to there: with the default half, a model that holds 131,072 tokens reads a 60,000-token document in one call, and a model that holds 32,768 tokens reads anything over 16,384 tokens in sections of 8,192. Notes then get an eighth of a section each, never less than 800 tokens. A rewrite keeps `long_input_chunk_tokens` sections whatever the model, since each section's result is one answer of at most about 4,000 tokens, and an earlier long message is still shortened past `long_input_tokens`, so several documents in one conversation do not fill the window together. A model whose window is not listed gets the fixed sizes below.

```toml
[agent]
long_input_tokens = 6000        # read section by section above this (0 = off)
long_input_chunk_tokens = 3000  # size of one section
long_input_window_share = 0.5   # share of a listed window a document may fill (0 = fixed sizes)
```

Sizes are estimated at 3.5 characters per token. Requests that carry their own
`tools` are left alone.

### Long written pieces

A model that answers at most about 4,000 tokens cannot write eight pages in one
call. When a request asks for a piece to be written ("write a grant draft of
about 8 pages", "rédige un rapport de 3 000 mots") and states a length above
`long_output_tokens` (a page counts as 500 words, a word as 1.5 tokens), the
engine first asks for a numbered outline, then writes each section in its own
call. Each call sees the request, the outline, the material (the notes, when a
long document was pasted) and the first sentence of every section before it.
The sections come back in order under the outline's headings; there is no final
rewrite. A request that states no length is answered as usual. The chat shows
"Writing the outline", then "Writing section 2 of 6", while it works.

```toml
[agent]
long_output_tokens = 3000          # written in sections above this stated length (0 = off)
long_output_section_tokens = 1200  # most one section may take
long_output_max_sections = 8       # most sections in the outline
```

## Attaching Documents and Recordings

In the desktop and browser app the paperclip beside the message box attaches a
file; dragging a file onto the chat box does the same. A PDF, Word (`.docx`),
text or Markdown file is read to text by the engine (up to 20 MB). A meeting
recording (`.mp3`, `.m4a`, `.wav`, `.ogg`, `.webm`) is transcribed first, which
takes a while on a laptop (the box says "Transcribing the recording…"), and
needs speech-to-text to be available. Several files can be attached to one message, picked together or one after another; each shows as a chip above the box, with a cross to remove it, and attaching a file with the same name again replaces the earlier one.

Sending puts what you typed, a `---` line, then each file's text under its own `--- <file name>` line, in one message, so the long-text reading above applies and each document keeps its name. Without a typed instruction, one document gets "Summarise this document.", several get "Summarise each document.", and recordings alone get a request for the minutes: decisions, actions with owner and deadline, open questions, figures and names quoted as said. The engine route behind it is `POST /v1/connectors/upload/extract`
(multipart `file`; answers `filename`, `text`, `chars`; 413 over 20 MB, 415 for
another type).

A message over the limit shows a hint under the box: it will be read section
by section and take a few minutes, and attaching the file works too. The paste
is never blocked. The limit is Settings, Model Defaults, "Long text hint"
(default 6,000 tokens, counted at 3.5 characters per token).

While the engine reads a long document section by section, the chat shows
"Reading the document section by section…" in place of the answer, until the
first words arrive. The engine sends it as a `status` event ahead of the
streamed answer.

## Switching Models

You can change the default model at any time:

**Edit the config:**

```bash
# Open the config file
${EDITOR:-nano} ~/.openjarvis/config.toml
# Change default_model to your preferred model
```

**Pull and switch in one step:**

```bash
ollama pull deepseek-r1:14b
jarvis ask -m deepseek-r1:14b "Hello"
```

**Use an environment variable:**

```bash
OPENJARVIS_MODEL=qwen3.5:9b jarvis ask "Hello"
```

## Voice mode

Run `jarvis chat --voice` to type a message or press Enter to record speech.
In an interactive terminal, speech models warm up in the background. Only
local TTS backends receive warm-up syntheses.

Replies play sentence by sentence, with at most one additional chunk prefetched.
Ctrl+C interrupts playback and discards queued speech. A backend request already
in progress may finish after the interrupt; the session waits for it before
starting another synthesis request.

## Troubleshooting

**"No running engine found"** -- Make sure Ollama is running. Start it with `ollama serve` or open the Ollama desktop app.

**"Model not found"** -- Pull the model first with `ollama pull <model-name>`. List available models with `ollama list`.

**Slow responses** -- Use a smaller model (`qwen3.5:4b`). Check available memory; models need RAM roughly equal to their parameter count in GB (e.g., 9B model needs ~9 GB).

**Want to add tools later?** -- Switch to the [Code Assistant](code-assistant.md) or [Deep Research](deep-research.md) config. Simple chat is intentionally minimal.

**Browser app not loading** -- Make sure both the backend (`jarvis serve`) and frontend are running. The `./scripts/quickstart.sh` script starts both automatically.
