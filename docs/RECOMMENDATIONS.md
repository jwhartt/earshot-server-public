# Recommendations: "Up next for you" and Ask

Earshot can suggest what each listener should hear next, and (optionally) answer requests like *"something spooky but short for tonight"*. Everything runs on your own server.

| Feature | Needs AI? | What it does |
|---|---|---|
| Up next for you | No | Picks from your library based on each listener's finished books, favorites, series order, authors, narrators and genres. New listeners see the newest books. |
| AI-ranked picks | Yes | The model chooses the order and adds a one-line description of each book. The reason ("Because you finished Dracula", "More from Mark Twain") always comes from the listener's real history. |
| Ask | Yes | The listener types what they're in the mood for. They get up to 3 books from your library, and up to 3 real books you don't have yet, which they can request with one tap. |

Rules that always apply:
- Finished books, books in progress and books marked **Not interested** (for 30 days) are never suggested.
- A later book in a series is never suggested before an unread earlier one.
- The AI can only choose from books the server offers it, by number. Anything else it says about your library is ignored.
- Suggested books outside the library are only shown after [Open Library](https://openlibrary.org/) confirms they exist. Only the suggested title and author are sent; nothing about the listener.
- The next unread book of a series you're reading always comes first.
- The model never writes the reason a book was picked; small models confidently get authors and comparisons wrong. Its one-line description is dropped if it names any other library book or an author who didn't write that book.
- Ask is a conversation: the app sends back the last few turns, so "shorter" or "not that one" work, and books already suggested aren't suggested again. Nothing about the conversation is stored on the server.
- When a listener asks for books by a particular author, only that author's books are shown. If the library has none, the listener is told so plainly (a sentence the server writes, not the model) along with books by that author they could request.
- When a listener asks for something short, quick or for tonight, on-shelf picks over about 6 hours, and suggested books outside the library over about 500 pages, are left out.
- If the model is slow (`AI_TIMEOUT_SECONDS`) or unavailable, listeners get the rule-based picks instead of an error.

## Turn on AI with Ollama

You need [Ollama](https://ollama.com/) and a GPU with about 6 GB of free memory for an 8B model. Run Ollama as its own container on a private Docker network, with **no published port**, so only Earshot can reach it.

1. Check that Docker can use your GPU (requires the NVIDIA Container Toolkit):
   ```bash
   docker run --rm --gpus all ubuntu nvidia-smi
   ```
2. Create a private network and start Ollama (example `/opt/ollama/docker-compose.yml`):
   ```bash
   docker network create ai
   ```
   ```yaml
   services:
     ollama:
       image: ollama/ollama:latest
       container_name: ollama
       restart: unless-stopped
       environment:
         - OLLAMA_KEEP_ALIVE=-1    # keep the model loaded (avoids slow cold starts)
         - OLLAMA_NO_CLOUD=true    # local models only
       volumes:
         - /path/to/ollama/models:/root/.ollama/models
       deploy:
         resources:
           reservations:
             devices:
               - driver: nvidia
                 count: all
                 capabilities: [gpu]
       networks: [ai]
       # no "ports:" on purpose
   networks:
     ai:
       external: true
   ```
   ```bash
   docker compose up -d
   docker exec ollama ollama pull llama3.1:8b
   ```
3. Attach Earshot to the same network. In Earshot's compose file:
   ```yaml
   services:
     earshot:
       networks:
         - ai          # keep any networks you already use
   networks:
     ai:
       external: true
   ```
4. In Earshot's `.env`:
   ```bash
   AI_PROVIDER=ollama
   OLLAMA_URL=http://ollama:11434
   OLLAMA_MODEL=llama3.1:8b
   ```
5. Recreate Earshot and check it can reach Ollama:
   ```bash
   docker compose up -d --force-recreate
   docker exec earshot python3 -c "import urllib.request;print(urllib.request.urlopen('http://ollama:11434/api/version').read())"
   ```

The app shows the Ask button only when `GET /api/capabilities` reports `"ask": true`.

## Choosing a model

`llama3.1:8b` is the default: in testing on an RTX 2080 Ti it answered in about 8 seconds from a cold start, used exact library titles and suggested real books. Larger models may know more books but are slower. Any chat model installed in Ollama works; set `OLLAMA_MODEL` and restart Earshot. "Thinking" models (Qwen 3, DeepSeek-R1) are asked not to think, so they reply faster.

## Settings

| Setting | Default | Meaning |
|---|---|---|
| `AI_PROVIDER` | `none` | `none` (rule-based picks only) or `ollama` |
| `OLLAMA_URL` | `http://ollama:11434` | Ollama's address on your private Docker network |
| `OLLAMA_MODEL` | `llama3.1:8b` | Model to use |
| `AI_TIMEOUT_SECONDS` | `20` | Seconds to wait before falling back to rule-based picks (3–120) |
| `AI_ASK_PER_HOUR` | `20` | Ask requests per listener per hour |
| `AI_KEEP_ALIVE` | *(empty)* | How long Ollama keeps the model loaded (`30m`, `24h`, `-1` = always). Empty uses Ollama's `OLLAMA_KEEP_ALIVE` |
| `AI_LOAD_TIMEOUT_SECONDS` | `300` | Longest wait when loading the model in the background (30–900) |
| `AI_NUM_CTX` | `8192` | Tokens the model reads per request (2048–32768). Ollama silently drops the start of a prompt that doesn't fit, which is where the rules are. 8192 fits 40 described books plus a conversation; an 8B model at 8192 uses about 6 GB of GPU memory |
| `AI_TEMPERATURE` | `0.2` | 0–1. Lower gives more consistent picks |
| `AI_EMBED_MODEL` | `nomic-embed-text` | Small local model for meaning search (below). Empty = keyword matching only |
| `BOOK_LOOKUP` | `openlibrary` | `openlibrary` confirms off-shelf suggestions; `none` hides them |

## Meaning search

Ask finds candidate books two ways and combines them: by keywords, and by meaning. For meaning search, a small local model (`AI_EMBED_MODEL`, default `nomic-embed-text`, about 275 MB) turns each book's title, author, genres and description into a vector, a list of numbers that captures what the book is about. Requests are turned into vectors the same way, so "something cozy" or "funny for a long drive" finds books whose descriptions fit even when they share no words. The same vectors catch a chat-model description that reads much more like another library book than the one it's attached to; it's replaced by the book's own catalogue sentence.

- Pull the model once: `docker exec ollama ollama pull nomic-embed-text`.
- Earshot builds the index about 30 seconds after it starts and updates it every 10 minutes for new or changed books. Vectors are stored in the database (about 3 KB per book). To build it immediately: `docker exec earshot python -m earshot.evaluate index`.
- Everything stays on your server: only book text and the listener's request go to your Ollama container.
- If the model isn't pulled or doesn't answer, Ask uses keyword matching and tries again 10 minutes later (log: `Meaning search unavailable`).
- With `OLLAMA_KEEP_ALIVE=-1` the embedding model also stays loaded, alongside the chat model (well under 1 GB of GPU memory).

## Measuring quality

Two commands run inside the Earshot container and use your own library. They only print to your terminal.

```bash
docker exec earshot python -m earshot.evaluate metadata
docker exec earshot python -m earshot.evaluate ask --user <username>
```

- `metadata` shows how many books have a real description and a useful genre, and how many are in the meaning-search index. Books with neither are invisible to requests like "something cozy", whatever the model.
- `ask` also adds up to three "outside the library" questions for genres with under 3% of the library's books (a psychological thriller, World War II history, better habits, small-town romance, a celebrity memoir, a bedtime story, true crime): each must offer books to request and push at most one library book.
- `ask` builds test questions from the library (a specific author you own, an author you don't, short books, your top genres, follow-ups, an attempt to override the rules), runs each through Ask with the real model, and checks the answers. It prints PASS or FAIL with the reason for each, a score, the average answer time, and answers to judge by eye (mood requests). Use `--seed 1` to repeat the same author and genre choices when comparing settings or models. The test answers use that listener's history, skip their finished books, and don't count toward their hourly limit.

Run `ask` before and after changing a setting or model, and compare the scores.

## Troubleshooting

| Symptom | Fix |
|---|---|
| Ask button missing in the app | `AI_PROVIDER` isn't `ollama`, or Earshot wasn't recreated after editing `.env`. |
| Picks never say why in the AI's words | Check `docker logs earshot | grep "AI request"`. `URLError` means Earshot can't reach Ollama: both containers must be on the `ai` network. `TimeoutError` means the model is too slow; raise `AI_TIMEOUT_SECONDS` or use a smaller model. |
| No "not in your library" suggestions | Open Library couldn't be reached or didn't confirm the books. Check `docker logs earshot | grep "Book lookup"`. |
| First answer after a while is slow, or `TimeoutError` after the model was idle | The model was unloaded and loading it from disk takes longer than `AI_TIMEOUT_SECONDS`. Earshot then loads it in the background (log: `AI model loaded in …s`), so the next request is fast. To avoid cold starts entirely, keep it loaded: `OLLAMA_KEEP_ALIVE=-1` on the Ollama container (uses about 5 GB of GPU memory permanently for an 8B model). Earshot also preloads the model when it starts. |

Earshot never logs prompts, request text or listening history: only timing and error types.
