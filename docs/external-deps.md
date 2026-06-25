# External API Research

The Web Search Service (see [`services.md`](services.md)) is the only thing in the system that talks to external APIs. As of June 2026, the candidates for the "external web search" slot are below. Pricing and limits are current at time of writing — re-check before committing.

**TL;DR:** Tavily is the default choice for an AI-agent use case like ours. Brave Search is a strong runner-up with the best price-to-quality ratio on raw results. Skip DuckDuckGo for anything beyond dev tinkering.

---

## Comparison table

| Provider    | Free tier            | Paid entry tier            | Best for                                  | Independent index? |
|-------------|----------------------|----------------------------|-------------------------------------------|--------------------|
| Tavily      | 1,000 credits/month  | $30/mo (4,000 credits)     | AI agents / RAG pipelines (purpose-built) | No (aggregator)   |
| Brave       | 2,000 queries/month  | $3 / 1,000 (after 2k free) | General web search with privacy           | Yes                |
| SerpAPI     | 100 searches/month   | $50/mo (5,000 searches)    | Google SERP fidelity, shopping, local      | No (Google proxy) |
| Bing v7     | 1,000 txns/month     | $15 / 1,000 (S2 tier)      | Microsoft ecosystem, broad index          | No (Microsoft)    |
| Google CSE  | 100 queries/day      | $5 / 1,000 (after free)    | Custom-site search, Google SERP           | No (Google)       |
| DuckDuckGo  | N/A (no official API)| N/A                        | Don't use for production                  | Yes                |

---

## Tavily

- **What it is:** Search API purpose-built for AI agents. Returns pre-cleaned content with relevance scoring, structured outputs, and an optional inline answer.
- **Endpoints:** `search`, `extract` (page content), `crawl`, `map`, `research` (multi-step, costs 8 credits).
- **Pricing:** Free = 1,000 credits/month. Developer = $30/mo for 4,000 credits. Most useful features (`include_answer`, advanced filters) require paid tier.
- **Credit cost:** Search/extract/crawl = 1 credit; map = 2; research = 8.
- **Rate limit:** 30 req/sec on all paid tiers.
- **Why we like it:** Lowest post-processing burden. Output is already shaped for an LLM to consume. Built-in relevance scoring saves us a ranking step.
- **Why we might not:** It's an aggregator — we don't control which sources it pulls from. For research where source diversity matters more than snippet quality, a direct index might be better.

## Brave Search

- **What it is:** Search API with an independent web index (not Google or Bing). Privacy-focused. Has a "Summarizer" AI feature.
- **Pricing:** Free = 2,000 queries/month at 1 QPS. Pro Data = $3 CPM after the 2k free. Pro AI = $5 CPM with grounding + AI snippets.
- **Why we like it:** Best price-to-quality for raw web search. Independent index gives different (sometimes better) results than Google for niche topics.
- **Why we might not:** Free tier is 1 QPS — slow for parallel queries. Page content extraction is separate (extra calls, extra cost).

## SerpAPI

- **What it is:** Scrape-as-a-service for Google SERPs. Returns the same data Google does, including ads, knowledge panels, "People Also Ask," shopping, local pack.
- **Pricing:** Free = 100 searches/month. Production = $50/mo for 5,000.
- **Why we like it:** Only realistic way to get Google SERP fidelity (positions, features, ads).
- **Why we might not:** Raw SERP data — we have to clean it ourselves. More engineering work than Tavily/Brave.

## Bing Web Search v7

- **What it is:** Microsoft's search API. Migrated to Azure — keys come from an Azure resource.
- **Pricing:** Free = 1,000 txns/month at 3 TPS. Paid tiers start at $15/1k (S2 = web only).
- **Grounding with Bing:** A separate endpoint designed for LLM grounding — $14/1k, 1M txns/day cap. Only available through Azure AI Foundry.
- **Why we like it:** Mature, stable, big index.
- **Why we might not:** Azure-coupled. Grounding endpoint is locked to Foundry, so it's not useful as a standalone search call from our orchestrator.

## Google Programmable Search (CSE)

- **What it is:** Google's Custom Search Engine API. Free = 100 queries/day, then $5/1k.
- **Why we like it:** Google results, low cost at scale.
- **Why we might not:** Hard daily cap on free tier. Results are Google-web only (no News, Images, etc. without separate APIs). Not great as a primary search API for a chat agent — better as a site-scoped search.

## DuckDuckGo

- **What it is:** No official API. The `duckduckgo.com` HTML endpoint and the `api.duckduckgo.com` Instant Answer endpoint can be scraped.
- **Practical limits (community consensus):** ~30 req/min before CAPTCHA or HTTP 429.
- **Verdict:** Don't use for anything beyond personal tinkering. No SLA, no docs, will break. If we ever want DDG specifically (privacy reasons), use Brave instead — same privacy posture, real API.

---

## Page content extraction

A search API returns snippets; an LLM often needs full page text to synthesize well. Two options:

1. **Provider does it for us.** Tavily's `extract` endpoint and Brave's `extra_snippets`/`summarizer` cover this. Less code.
2. **We fetch and parse.** HTTP GET + HTML-to-text (e.g., `trafilatura`, `readability-lxml`). More flexible, more failure modes (JS-rendered pages, paywalls, robots.txt).

`> OPEN:` Provider does it for us is the v1 default — Tavily's `extract` if we go Tavily.

---

## Recommendation for v1

Start with **Tavily**:
- Designed for exactly this use case (LLM + RAG).
- Free tier is enough for development and light personal use.
- Adding Brave as a secondary provider is a small change later (the Web Search Service abstraction in [`services.md`](services.md) is the whole point).

Decide on Tavily vs Brave by re-reading [`tech-choices.md`](tech-choices.md) — the relevant OPEN question is "search provider."

---

## Sources

- [Tavily pricing](https://tavily.com/) — verified June 2026
- [Brave Search API pricing](https://brave.com/search/api/) — verified June 2026
- [SerpAPI pricing](https://serpapi.com/pricing) — verified June 2026
- [Microsoft Bing Search API pricing](https://www.microsoft.com/en-us/bing/apis/pricing) — verified June 2026
- [Google Programmable Search Engine](https://programmablesearchengine.google.com/about/) — verified June 2026
