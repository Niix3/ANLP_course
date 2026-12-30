# Lab 01. File organizer agent

Dialog agent that reads `workspace/input`, moves files into `workspace/data`, keeps `workspace/catalog.json`, and stores excerpts in Elasticsearch through MCP.

The ReAct loop is the library graph from `langchain.agents.create_agent` (LangChain 1.5.2 / LangGraph 1.2.25).

## Setup

Python 3.13 and Docker.

Create `.env`:

```env
LLM_API_KEY=
LLM_BASE_URL=
LLM_MODEL=
LLM_TEMPERATURE=0
ES_URL=http://localhost:9200
ES_INDEX=lab01-excerpts
WORKSPACE=workspace
RECURSION_LIMIT=80
WEB_FETCH_TIMEOUT=15
```

The gateway must support OpenAI-style Chat Completions and tool calls. If the model rejects `temperature`, set `LLM_TEMPERATURE=none`. `.env` is gitignored.

```powershell
python -m venv .venv
.\.venv\Scripts\Activate.ps1
pip install -r requirements.txt
docker compose up -d
python -m lab01.check
python -m lab01
```

Exit with `/exit`. Each session writes `traces/session-*.jsonl`: messages, `run_id`, tool calls, observations, and graph nodes `model` / `tools`. Secrets are not written to traces.

Offline checks:

```powershell
python -m unittest discover -s tests -v
```

Rebuild or dump the index:

```powershell
python scripts/export_index.py
```

Elasticsearch `8.17.3` listens on `http://localhost:9200`, index `lab01-excerpts`. The agent starts `mcp_elastic/server.py` over stdio.

## Graph

Nodes: `model` and `tools`.

```mermaid
graph TD
    START([START]) --> model
    model -->|tool_calls| tools
    model -->|final answer| END([END])
    tools --> model
```

- `model` calls the LLM with the system prompt, message history, and tool schemas.
- If the reply contains `tool_calls`, control goes to `tools`.
- `tools` runs the calls and appends `ToolMessage` with the same `tool_call_id`.
- Control returns to `model`. The `messages` channel appends; it does not replace history.
- A turn ends when the model returns no tool calls.
- A loop stops at `RECURSION_LIMIT` (default 80).

History lives in the CLI process. Each user line is one `HumanMessage`. Tool calls and results stay paired; earlier turns are not appended twice.

`tools` includes eight file tools, `load_skill`, and MCP tools `upsert_excerpts`, `search_excerpts`, `update_document_path`.

## Tools

| Tool | Behavior |
| --- | --- |
| `read` | File text, truncation flag, SHA-256, stable `document_id` |
| `head` / `tail` | First or last `n` lines, `n` ≥ 1 |
| `grep` | Literal substring, 1-based line numbers, result cap |
| `ls` | One directory level: name, type, size |
| `write` | UTF-8 `overwrite` or `append`; creates parent folders in the workspace |
| `move` | Relocates a file; no silent overwrite; bytes unchanged |
| `web_fetch` | HTTP(S) with timeout, status, text, truncation |
| `load_skill` | Full text of one skill |

Paths are relative to `workspace`. Absolute paths, `..`, and links outside the workspace return an error observation. `skills` cannot be rewritten or moved.

## Skills

The system prompt lists only name and purpose. Full procedure loads through `load_skill`, one skill per call.

- `workspace/skills/organize_files/SKILL.md` — inspect `input`, move files, update the catalog
- `workspace/skills/index_excerpts/SKILL.md` — verbatim excerpts and Elasticsearch

If a request needs both, organize first, then index.

## Data

`workspace/input` has 12 small UTF-8 files across courses, projects, and meetings, including empty `inbox/empty.txt`, ambiguous `inbox/mixed-note.md`, and two `readme.md` files in different folders. `workspace/data` starts empty. Two extra files for a live session sit in `workspace/to_add`.

Catalog document fields: `document_id`, `original_path`, `current_path`, `title`, `category`, `content_hash`, `indexing_status`. `document_id` comes from the catalog if the file is known, otherwise UUIDv5 of the original path. Hash is over file bytes.

Elasticsearch excerpt fields: `excerpt_id`, `document_id`, `current_path`, `title`, `category`, `text`, `start_line`, `end_line`, `content_hash`, `indexed_at`. The same `excerpt_id` replaces the record. After a move, `update_document_path` updates `current_path`. A failed index write is an error, not a success.

## Sample dialog

1. `Look at input and sort the documents into data by topic.` For `inbox/mixed-note.md`, answer where it should go, for example `unsorted`.
2. `What is in the projects folder now?`
3. `Move the search note mapping.md to the courses folder.`
4. `Extract excerpts from the index and search files and save them to Elastic.`
5. `Search Elastic for indexes and open the source file.`
6. Copy new files into the open session:

```powershell
Copy-Item workspace\to_add\* workspace\input\
```

7. `I added files. Sort only the new ones.`

Reindexing an unchanged file must not add excerpts. After a move, search must return the new `current_path`.

## Results

The demonstration session organized 12 input files into `data/courses`, `data/projects`, `data/meetings`, and `data/unsorted`. `inbox/mixed-note.md` stayed in `input` until the user chose `unsorted`. `mapping.md` was moved to `data/courses`, then indexed and moved again to `data/meetings`.

Two files from `to_add` were copied into `input` during the open session and sorted without duplicating earlier documents. Three documents have two excerpts each in `workspace/index_export.jsonl`. Reindexing `nlp-indexes.md` kept two records. After the second move, search returns `data/meetings/mapping.md`.

Traces:

- `traces/session-20261230-201046.jsonl` — organize, clarify, move, index, search, reindex, path update, live input, path errors
- `traces/session-20261230-201447-errors.jsonl` — `head` with `n = 0` and a move conflict

`workspace/input` holds the original fixture set again. `workspace/data` and `workspace/catalog.json` are the organized result.

## Limits

CLI history is in memory until `/exit`. Tools cannot leave `workspace`. Replacing indexed file contents and deleting old excerpt versions are out of scope.
