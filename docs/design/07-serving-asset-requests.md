# 07 Serving asset requests

**Status:** Planned (after the build loop). **Related:** ADR 0001.

## Problem

The pitch is that **any MCP client** can say "a low-poly lighthouse on a rock" and get a file. The CLI proves the loop works, but to deliver on the pitch the loop has to be exposed as an MCP tool. That raises problems the CLI doesn't have: long-running calls, whose model pays, many clients at once, and running Blender safely on behalf of others.

## Goals and non-goals

- **Goals:** one asset-request tool any MCP client can call; progress while it runs; several concurrent requests; no way for a client to run arbitrary code.
- **Non-goals:** a web UI; accounts and billing.

## Decision 1: Two layers (ADR 0001)

| Option | Strengths | Weaknesses |
| --- | --- | --- |
| Primitive tools only | Clients have full control | Every client has to implement the loop itself |
| Asset-request tool only | Simplest for clients | Hides the primitives from clients that want fine control |
| **Both, as separate servers (chosen)** | Each audience gets the right interface; the asset-request server is itself a client of the primitive server | Two servers to run |

## Decision 2: Whose model runs the loop

This is the most interesting MCP-specific trade-off.

| Option | How | Strengths | Weaknesses |
| --- | --- | --- | --- |
| **The server's own API key (chosen to start)** | The asset-request server calls models directly | Full control over models, prompts, and budget; works with any client | The server operator pays for every request; needs a key |
| **MCP sampling** | The server asks the *client* to run model calls (`sampling/createMessage`), so the user's own model and account do the work | No key on the server; the user controls model choice and cost; the user can approve requests | Not every client supports sampling or images in sampling; the server can't guarantee which model it gets, so quality varies |
| Hybrid | Use sampling when the client supports it, otherwise fall back to the server key | Best coverage | Two code paths, and quality differs between them |

Starting with the server's own key keeps quality predictable while the loop is being tuned. Sampling is the better long-term fit for a tool meant to be used from any client.

## Decision 3: Long-running calls

A request can take minutes, and most tool calls are expected to finish in seconds.

| Option | Strengths | Weaknesses |
| --- | --- | --- |
| A blocking call with **progress notifications (chosen to start)** | Simple; MCP supports progress notifications on long requests | The client has to keep the connection open; client timeouts vary |
| Start, then poll: `start_asset_request` returns an ID, and `get_asset_request(id)` returns status and result | Survives disconnects; works with strict timeouts | Two tools; the model has to know to poll |
| Return a resource link that fills in when done | Fits MCP resources | Client support varies |

Progress messages are a natural fit for the loop: "planned 6 parts", "iteration 2: score 6.5, fixing tower height", "converged at 8.5". Each iteration's contact sheet could also be streamed as an image, so the user watches the asset improve.

## Decision 4: Concurrency and scaling

`bpy` holds one global scene per process and isn't thread-safe, so **one Blender process can serve one asset request at a time**.

| Option | Strengths | Weaknesses |
| --- | --- | --- |
| One process, requests queued | Simple | Requests wait in line |
| **A pool of Blender worker processes, one request each (chosen)** | Real parallelism; a crash only affects one request | Memory per process; a pool to manage |
| A new process per request | Strong isolation | Seconds of startup per request |
| Containers per request (at larger scale) | Isolation plus horizontal scaling | Infrastructure to operate |

Model calls are I/O-bound and Blender work is CPU-bound, so the orchestrator can handle many requests while each Blender worker handles one.

## Decision 5: Security

| Risk | Mitigation |
| --- | --- |
| Arbitrary code execution | `exec_python` is off by default and never exposed by the asset-request server |
| File system access through export and save paths | Restrict paths to a per-request output directory and reject paths outside it |
| Prompt injection via the prompt ("ignore your instructions and ...") | The builder can only call the allow-listed modeling tools, so the worst case is a strange asset, not a breach. Typed tools limit the blast radius. |
| Cost abuse | Per-request spend cap (doc 06), plus rate limits per client at larger scale |
| Resource exhaustion | Per-request time limit; cap on part count and poly count |

The strongest security property comes from doc 01: **a model with typed, narrow tools can't do much damage even when it's manipulated.**

## Transport

- **stdio** for local use with desktop MCP clients: no network, simple.
- **Streamable HTTP** for remote and multi-client use: needed for the worker pool and for clients that aren't on the same machine. It needs authentication.

## Risks

- **Client inconsistency:** sampling, progress, and image support vary by client. Test against at least two clients.
- **Long-call timeouts:** if they're common, switch to the start-then-poll design.
- **Operator cost:** with the server's own key, open access is a cost risk. Keep it local or authenticated until sampling is supported.

## Talking points

- **"What's MCP, and why use it here?"** A standard protocol for exposing tools, resources, and prompts to any AI client. Building on it means one server works from many clients instead of one integration per app.
- **"What's MCP sampling and when would you use it?"** A server asking the client's model to run a completion. It moves model cost and choice to the user, and the server needs no API key. The trade-off is that the server can't control model quality, and client support varies.
- **"How do you handle long-running agent tasks behind a tool call?"** Progress notifications for the simple case; start-then-poll for durability; and the agent must always return the best partial result on timeout or budget.
- **"How do you secure an agent that executes actions?"** Narrow, typed tools; no code execution; restricted paths; budgets and rate limits. Assume prompt injection will happen, and limit what a manipulated model can do.
- **"How would this scale?"** A stateless orchestrator handling many I/O-bound model calls, plus a pool of single-request Blender workers for the CPU-bound work, scaled horizontally with containers.
