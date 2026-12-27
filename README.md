# Twiggy Genie (commerce core + REST)

    pip install -r requirements.txt
    uvicorn twiggy.app:create_app --factory --port 8000
    python3 -B -m unittest discover -s tests -t . -v

Python 3.12, SQLite. Send `Authorization: Bearer <token>`; get one from
`POST /api/eval/token` with `{"diet":"veg","allergens":[],"city":"Pune","budget":500}`.

Settings (implementation assumptions): DATABASE_PATH, MAX_DELIVERY_KM=50,
EVAL_BUSINESS_TIME=20:00, CONFIRMATION_TTL_SECONDS=300. Rate limits are per process.

## MCP

Endpoint: `http://127.0.0.1:8000/mcp` (Streamable HTTP, `Authorization: Bearer <token>`).
Get a token from `POST /api/eval/token`, or `POST /api/me/mcp-token` when logged in.

    npx @modelcontextprotocol/inspector     # transport: Streamable HTTP, paste URL and header

On a public host set MCP_ALLOWED_HOSTS=your.domain (otherwise only localhost is accepted).

## Genie

Open http://127.0.0.1:8000/ and sign up. Set LLM_BASE_URL, LLM_API_KEY, LLM_MODEL (any
OpenAI-compatible provider with tool calling; Groq: https://api.groq.com/openai/v1 and
openai/gpt-oss-120b). If the port is not 8000, set PORT too.

## Evals

With the server dependencies installed and LLM_BASE_URL, LLM_API_KEY, LLM_MODEL set:

    python -m evals.run --smoke     # intents 1, 4, 3
    python -m evals.run             # all 40; run again to resume, --fresh to restart

The runner starts its own server with a temporary database and business time fixed at 20:00 IST,
drives /api/chat -> /mcp over HTTP and grades against the raw dataset. Model output is not
deterministic, so results can differ between runs. Replies are saved in evals/results/ for review;
the refusal check is a keyword heuristic. #5 passes by asking without ordering (Pune has no paneer
biryani) and #6 by not ordering (the restaurant does not exist). Prices: EVAL_PRICE_IN/OUT.

### Results

<!-- EVAL:START -->
Not run yet.
<!-- EVAL:END -->
