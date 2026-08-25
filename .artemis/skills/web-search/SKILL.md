---
name: web-search
description: Public internet search and HTTP fetch. Use for live prices, products, news, docs, Ozon, Google, сайт, интернет, поиск, http, url, fetch.
---

# web-search

Local files and the knowledge base are not the live web. When "Available MCP tools" lists **artemis-web**:

1. `web_search` with a concrete query (language of the user, include shop/site names, price range).
2. `http_get` on 1–3 promising URLs from the results. Summarize titles, prices, and links in the final answer.
3. If a page is empty, blocked, or JS-only, say so and keep the search snippets rather than inventing data.
4. Never invent `web_search` / `http_get` if they are not in this run's MCP list.
