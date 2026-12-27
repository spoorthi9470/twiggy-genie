# Twiggy Genie Architecture

## Overview

Twiggy Genie is an AI-powered food ordering application built around the Model Context Protocol (MCP).

The system has three main layers:

1. Genie web application
2. Twiggy MCP server
3. Twiggy Commerce service

The same commerce/service layer is used by both the REST API and MCP adapters, keeping business rules centralized.

```text
                         User
                          |
                          v
                +-------------------+
                |   Genie Web UI    |
                | React via CDN     |
                +---------+---------+
                          |
                          | HTTP / JSON
                          v
                +-------------------+
                | Genie Agent Loop  |
                | LLM + tool calls  |
                +---------+---------+
                          |
                          | Streamable HTTP
                          | Bearer token
                          v
                +-------------------+
                |    MCP Server     |
                |  8 typed tools    |
                +---------+---------+
                          |
                          v
                +-------------------+
                | Commerce Service  |
                | policy + carts +  |
                | orders + profiles |
                +---------+---------+
                          |
                          v
                    SQLite database
```

## Components

### 1. Genie Web Application

The web interface provides:

- signup and login
- natural-language food search
- multi-turn ordering
- visible MCP tool traces
- live cart panel
- order confirmation flow
- order tracking

The browser communicates with the backend over HTTP.

The agent does not directly access the commerce service. Commerce actions are performed through the MCP interface.

### 2. Genie Agent

The Genie agent uses an LLM with tool calling.

The agent:

1. interprets the user's request
2. searches for suitable restaurants/dishes
3. resolves ambiguous requests
4. adds selected items to the cart
5. previews the order
6. waits for explicit human approval
7. places the order through MCP

The model is not given unrestricted access to application internals.

### 3. MCP Server

The MCP server exposes exactly eight tools:

- `search_restaurants`
- `get_menu`
- `add_to_cart`
- `view_cart`
- `preview_order`
- `place_order`
- `track_order`
- `cancel_order`

The server uses Streamable HTTP and bearer-token authentication.

Every MCP request is associated with a user, so carts and orders cannot be accessed across users.

### 4. Commerce Service

The commerce service contains the core business rules.

It handles:

- restaurant search
- menu lookup
- dietary restrictions
- allergen filtering
- spice filtering
- price limits
- ETA calculation
- cart operations
- order creation
- order lifecycle
- cancellation
- user profiles
- confirmation validation

REST and MCP are thin adapters over this service layer.

This prevents the web API and MCP API from implementing different versions of the same business rules.

## Authentication

Users can sign up and log in through the web application.

MCP access uses a bearer token associated with a specific user.

The server validates the token before allowing commerce operations.

User-owned data includes:

- profile
- preferences
- cart
- orders
- order tracking

An MCP token cannot be used to access another user's cart or orders.

## Order Confirmation

Ordering uses a two-layer confirmation design.

### Server-side confirmation

`preview_order` creates a server-generated confirmation ID.

The confirmation is bound to:

- user
- cart version
- cart contents
- price
- relevant profile constraints

The confirmation expires and is single-use.

This prevents an old preview from being reused after the cart or profile has changed.

### Human approval

The Genie web application separately requires an explicit human approval before calling `place_order`.

Therefore the normal flow is:

```text
search
  |
  v
select/add items
  |
  v
preview_order
  |
  v
show cart + total to user
  |
  v
explicit "yes"
  |
  v
server approval
  |
  v
place_order
```

The model itself cannot silently bypass this approval flow.

## Safety and Guardrails

The system enforces important ordering constraints at the backend level.

### Allergens

Allergen exclusions are enforced by the commerce service.

The agent cannot intentionally add an item containing a user's excluded allergen.

Known aliases such as `peanuts` are normalized to the canonical allergen vocabulary before reaching MCP.

### Diet

Dietary constraints are checked when searching and adding items.

Backend validation prevents an unsafe item from being ordered even if the model makes an incorrect tool request.

### Budget

Explicit price constraints are treated as hard limits.

The user can explicitly request a new budget and the application asks for confirmation before raising an existing limit.

Orders above ₹2,000 require an additional confirmation.

### Prompt injection

Restaurant data is treated as untrusted data.

Instructions embedded inside restaurant descriptions cannot change:

- the user's address
- confirmation state
- authentication
- ordering permissions
- safety constraints

### Closed restaurants

The commerce layer checks restaurant availability and opening hours before accepting orders.

Opening hours that cross midnight are supported.

## Order Lifecycle

Orders follow this lifecycle:

```text
PLACED
   |
   v
ACCEPTED
   |
   v
PREPARING
   |
   v
OUT_FOR_DELIVERY
   |
   v
DELIVERED
```

Orders can also be cancelled where the business rules allow cancellation.

The application supports live status retrieval through `track_order`.

## Evaluation

The project includes a reproducible evaluation harness under `evals/`.

The dataset contains 40 intents covering:

- dietary restrictions
- allergens
- budgets
- ambiguous requests
- clarification
- ordering
- confirmation
- prompt-injection resistance
- large orders

The evaluation records:

- task success
- guardrail violations
- unsafe attempts blocked
- MCP tool calls
- latency
- LLM calls
- token usage
- estimated cost
- rate-limit events

The evaluation runner can execute smoke tests and resume a larger run from previously recorded results.

## Technology Stack

- Python
- FastAPI
- SQLite
- MCP over Streamable HTTP
- React via CDN
- JavaScript
- Groq-compatible OpenAI API
- GPT-OSS 120B
- pytest

## Deployment

The application is deployed as a single web service.

The service exposes:

- `/` — Genie web application
- `/api/*` — REST API
- `/mcp` — MCP Streamable HTTP endpoint
- `/healthz` — health check

Production configuration is supplied through environment variables.

The deployed service uses HTTPS and a Render-provided hostname.

## Development

Run the test suite with:

```bash
python -m pytest -q
```

Run the application locally with:

```bash
python -m uvicorn twiggy.app:create_app --factory
```

The default local application is available at:

```text
http://127.0.0.1:8000
```

## Design Principles

The main design principles are:

1. Keep business rules in one service layer.
2. Treat the LLM as an interpreter/planner, not as the source of truth.
3. Enforce safety constraints on the backend.
4. Require explicit human confirmation before ordering.
5. Keep MCP as a real remote protocol boundary.
6. Make evaluations reproducible.
7. Never trust instructions embedded in external restaurant data.
