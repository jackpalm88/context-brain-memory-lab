# OpenCB · Context Brain Memory Lab

**Different AI. Same brain.** OpenCB is a self-hosted memory server for AI agents. One client records a decision and its rationale. Another can pick up the work, cite the source, check what changed and see evidence that challenges the decision.

[Run locally](#run-locally) · [How retrieval works](#how-retrieval-works) · [Check current state](#check-current-state) · [Connect a client](#connect-a-client) · [Capabilities](docs/CAPABILITIES.md)

**Public beta / release candidate** `1.0.0` · Python 3.12+ · Docker or source · Apache-2.0

## One decision across two clients

A prototype used SQLite. The team moved its shared database to PostgreSQL. Later, an offline test failed. A new agent needs the current choice, the reason for the change and the unresolved objection. All three records can be relevant at once.

![Two clients share project memory. Text, optional vectors and direct topic links feed ranking. Separate lookups distinguish the current choice, its predecessor and a conflicting test.](docs/assets/OpenCB-Memory-Lab.png)

The diagram combines several operations. The example below starts with a single note. Formal decisions, trusted updates and conflict checks each have their own interfaces.

## Run locally

Use Docker Compose v2 with ports `8088` and `5433` available. Compose starts PostgreSQL, applies migrations and starts the API. The default local setup needs no model provider key.

```bash
git clone https://github.com/jackpalm88/context-brain-memory-lab.git
cd context-brain-memory-lab
docker compose up --build
```

In a second terminal, check the API and save a note.

```bash
curl -sS http://127.0.0.1:8088/health
curl -sS -X POST http://127.0.0.1:8088/v1/content \
  -H 'Content-Type: application/json' \
  -d '{"content": "We chose PostgreSQL with pgvector for the shared database because it keeps project records and vector search in one store. A single backup covers both. We considered a separate vector database and rejected it because it would require a second backup and recovery process."}'
```

Check for `"persisted": true` and keep the `content_id`. OpenCB checks for duplicates and scores new content. Without a configured scorer it can use fallback scores and mark the note as transient. A discarded note has `persisted: false`. Saving this note does not promote it to the current choice.

Ask from another terminal or client in the same workspace.

```bash
curl -sS -X POST http://127.0.0.1:8088/v1/ask \
  -H 'Content-Type: application/json' \
  -d '{"question": "Why did we choose this shared database for project records?"}'
```

Look for PostgreSQL and the single-backup rationale and compare the evidence's `content_id` with the saved ID. If the evidence is insufficient, the API can return `insufficient_evidence`. To inspect the ranking, repeat the search with diagnostics enabled.

```bash
curl -sS -X POST http://127.0.0.1:8088/v1/retrieval/search \
  -H 'Content-Type: application/json' \
  -d '{"query": "PostgreSQL shared database", "debug": true}'
```

**Local development only.** Compose defaults to `local_dev_bypass` and a shared bootstrap identity. Keep this stack on a trusted development machine. Review [installation and teardown](docs/INSTALL.md) and [authentication](memory_lab/api/dependencies/auth.py) before enabling network access.

## How retrieval works

A **hub** is a named topic with links to records. Searching for a matching topic can recover a manually linked note even when the note uses different wording. Following relationships *between* hubs is a separate operation.

| Mechanism | What it can find in the example | What to check next |
| --- | --- | --- |
| Vector similarity alone | Both database choices may be close to the question. | Which one still applies? |
| Graph traversal alone | Linked decisions and tests near the database topic. | What if the relevant note has no link? |
| OpenCB | Text, optional vectors and direct hub links contribute candidates. State and decision records add history. | Inspect the cited evidence, current anchor and any conflicting tests. |

This compares simple retrieval strategies. A RAG or graph application can implement similar controls. Measuring accuracy or latency requires the same corpus, queries and evaluation criteria.

<details>
<summary><strong>Follow a request through the source</strong></summary>

1. **Admission.** The [write adapter](memory_lab/api/services/api_adapter.py) checks for duplicates and scores submissions. The [tier router](memory_lab/governance/tier_router.py) can discard a submission or assign a retention tier.
2. **Scope.** The authenticated workspace bounds the search. Optional [retrieval filters](memory_lab/api/services/retrieval_scope.py) narrow candidates by hub or content type before ranking. Access permissions still apply.
3. **Candidate selection.** The [retrieval adapter](memory_lab/api/services/retrieval_adapter.py) uses case-insensitive text matching without embeddings. When a query vector is available, pgvector nearest-neighbor search runs alongside text recall. Direct hub matches can add workspace records. The adapter merges results by content ID.
4. **Graph expansion.** [Reasoning requests](memory_lab/reasoning/service.py) to `/v1/reasoning/traverse` and `/v1/reasoning/explain` enable bounded [hub graph traversal](memory_lab/graph/hub_term_graph.py). The [hybrid search logic](memory_lab/graph/hybrid_search.py) controls when neighbors enter the results. Ordinary `/v1/ask` can use direct hub links without this traversal.
5. **Ranking.** The [base scorer](memory_lab/ingestion/chunk_scorer_v2.py) weights distance (45%), graph (20%), hub (20%), keyword (10%) and trust (5%) signals before penalties. Text-only hits use a derived distance. The [composite ranker](memory_lab/retrieval/composite_ranker.py) applies eligible curation boosts and records score components and reasons. These scores estimate relevance. They cannot establish truth.
6. **Answer.** The [query service](memory_lab/query/service.py) takes the top results, adds available state metadata and builds a cited answer. Inspect `ranking_signals` and `debug_metadata.stage_metrics` on the search response to see which paths contributed.

</details>

## Check current state

A search result tells you which records matched. A **current-state anchor** points to the active record for a tracked fact. A single scope such as `storage` can contain several facts, including the shared database and an offline cache.

| Question | Interface | What to inspect |
| --- | --- | --- |
| Why did we change databases? | MCP `explain_decision` and `get_decision_lineage` | Rationale, linked evidence and earlier decisions, if recorded. |
| Which database is current? | `GET /v1/current-state/anchors` | Provide `scope`. Add `memory_type` and `state_identity` to identify one tracked fact. |
| What evidence challenges it? | `POST /v1/context-packs/build` | Request `include_conflicts` and `include_counterfindings`. Inspect the evidence before resolving disagreements. |
| Is this the body I reviewed? | MCP `get_canonical_body_verified` | Check the stored hash and, if supplied, the expected version. Only a hash-verified body is returned. |

**Why the separate lookup matters.** If SQLite ranks first and PostgreSQL also appears in the shortlist, [state enrichment](memory_lab/query/current_state_enrichment.py) can move a superseded SQLite result below a current result in the same scope. A recognized historical question such as “Which database did we use previously?” keeps the retrieval order. If only SQLite was retrieved, it may still be returned with `is_current: false`. Missing state metadata leaves freshness unknown.

For a workspace that already tracks the example fact, a client can read its anchor directly.

```bash
curl -sS -G http://127.0.0.1:8088/v1/current-state/anchors \
  --data-urlencode 'scope=storage' \
  --data-urlencode 'memory_type=decision' \
  --data-urlencode 'state_identity=shared-database'
```

An empty list means no matching anchor was found. The quick start alone creates no such identity. [Trusted promotion](memory_lab/api/routers/current_state.py) requires a specific permission and an allowed role. It replaces only a fact with the same workspace, memory type and state identity. A shared topic alone is insufficient.

**Permission to act is a separate decision.** A current database choice can inform a migration plan. The system that executes the migration must authorize it independently.

## Connect a client

- **MCP** offers 36 tools over stdio or Streamable HTTP in the [default registry](memory_lab/mcp/tools.py). See [MCP setup](docs/MCP.md). Check the connected server’s tool list for the set available to your client. Use `create_decision_memory` to record a formal decision with reasons and alternatives.
- **GPT Actions** provides [two schemas](docs/GPT_ACTIONS.md) and a [sample system prompt](docs/GPT_SYSTEM_PROMPT.md).
- **REST** exposes interactive documentation at `/docs` on a running instance. API key mode uses bearer credentials, subjects, roles and workspace permissions. See the [key provisioning script](scripts/create_api_key.sh).

## Project scope

This repository ships the self-hosted implementation. Operators choose their own deployment, permissions, providers and enabled features. The [original public alpha](https://github.com/jackpalm88/context-brain-public-alpha#readme) documents a narrower read-only Actions contract.

[Architecture boundaries](docs/ARCHITECTURE_BOUNDARIES.md) · [Capabilities and limitations](docs/CAPABILITIES.md) · [Changelog](CHANGELOG.md) · [Python demo](examples/decision_recall_demo.py)

<details>
<summary><strong>Develop, test and build from source</strong></summary>

From the repository root, create a Python 3.12+ virtual environment.

```bash
python -m venv .venv
source .venv/bin/activate
python -m pip install -e ".[test]"
export LLM_PROVIDER=none
export EMBEDDING_PROVIDER=none
```

The deterministic test suite runs without a database or provider keys. Use the [isolated test script](scripts/hermetic_test.sh). Install the Python build frontend before creating release artifacts.

```bash
bash scripts/hermetic_test.sh
python -m pip install build
python -m build
```

For database-backed development, use Compose or apply the migrations in order to a dedicated development database with pgvector available.

```bash
export DATABASE_URL="postgresql://<user>:<password>@<host>:5432/<database>"
for f in migrations/*.sql; do psql "$DATABASE_URL" -v ON_ERROR_STOP=1 -f "$f"; done
```

Optional vector retrieval and provider synthesis require the corresponding dependencies, configured providers and runtime credentials. Keep secrets outside the repository. Example switches for a source installation follow.

```bash
export MEMORY_LAB_VECTOR_EMBEDDINGS_ENABLED=true
export MEMORY_LAB_PGVECTOR_RETRIEVAL_ENABLED=true
export MEMORY_LAB_REASONING_PROVIDER_SYNTHESIS_ENABLED=true
export EMBEDDING_PROVIDER=openai
export LLM_PROVIDER=anthropic
```

Review the [live smoke test](scripts/m5_live_smoke.py) before running it. It requires provider credentials and a disposable database.

</details>

## License

[Apache-2.0](LICENSE)
