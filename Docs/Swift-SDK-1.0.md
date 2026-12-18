# Official Swift SDK 1.0 migration

This experimental checkout uses [MCP Swift SDK 1.0.0](https://github.com/modelcontextprotocol/swift-sdk/releases/tag/1.0.0) at `b91d1f08f156dafb5028e59f652b02a2ead029fa`. SwiftPM selects the exact release. The build checks its source, lockfile and revision against [SDKSelection.json](../SDKSelection.json). The previous maintenance fork remains part of the historical pilot evidence.

## Scope

The four calculations stay in `CIDRToolCore`. The Swift SDK registers handlers through `setHandler`. A single domain envelope still supplies both JSON text and structured content. The server continues to advertise the same tools and embedded CIPS resource. The explicit false flags in legacy initialization and successful tool replies are retained for existing clients.

Clients using 2024-11-05, 2025-03-26, 2025-06-18 and 2025-11-25 use initialization. Clients using 2026-07-28 can discover the server and supply the version and client capabilities in per-request metadata. NetClaw compatibility uses its existing stdio path. The July path has separate tests. [Guide errors](CIPS-Guide.md) follow the request revision. The server is single-page and rejects unknown cursors for tools, resources and resource templates.

## Resource limits and cancellation

`BoundedStdioTransport` handles file descriptors, line limits, partial writes and stalled output. `PilotTransport` checks complete bounded frames before forwarding requests to the SDK. Four requests can be in flight. An additional eight wait as values in arrival order. This applies to ping as well. A further request receives a correlated overload error using the pilot's existing local code `-32000`. This preserves the earlier pilot’s response for existing clients.

The [approved SDK 1.1.0 design](https://github.com/modelcontextprotocol/swift-sdk/issues/319#issuecomment-7842905375) instead uses the standard JSON-RPC internal error `-32603` for overload and gives ping a separate bounded pool. The 1.0.0 release lacks those server admission controls. Revisit the adapter policy when a release includes them, including the implications for clients that inspect overload errors.

The SDK can register a long-lived subscription listener independently of resource subscriptions. The server explicitly sets `maximumSubscriptionStreams` to zero. A listener would otherwise hold a slot while the adapter waited for a final response. The regression opens four rejected listeners with late cancellation and then checks discovery and calculation.

Client replies and valid cancellation notifications can proceed while all slots are held. Queued cancellation removes the request. A running calculation checks cancellation at its boundaries. The adapter suppresses a cancelled reply and retains the slot through SDK completion. It cannot retract bytes already being written. These four synchronous tools have no external effects or interactive waits. Before introducing long-lived handlers, reassess task cancellation and cleanup with the SDK maintainers in [swift-sdk issue 319](https://github.com/modelcontextprotocol/swift-sdk/issues/319).

Only the two oldest negotiated revisions accept batches. Each batch has at most eight members. Individual execution slots can be reused while an aggregate reply is assembled. Request IDs stay reserved through delivery. Oversized results are replaced with correlated errors. The adapter closes the session on buffer exhaustion or broken framing. EOF starts shutdown, so clients should read their responses before closing input.

## Verification

Follow the [build and subprocess commands](../README.md#local-development). The Swift tests use an in-memory SDK pair to hold four real test handlers in elicitation, exercise FIFO recovery and check backpressure without timing assumptions. Only the test fixture sends prompts. The subprocess suites check schemas, literal semantics, cancellation, framing, batches and equivalence of modern and legacy calls. The Inspector scripts under `Tests/Inspector` accept an existing Node executable and Inspector package directory. They exercise legacy, automatic and modern negotiation locally.

The [Tier 1 announcement](https://blog.modelcontextprotocol.io/posts/swift-sdk-tier-1/) describes the SDK. The application requires independent platform qualification. The manual macOS 15 workflow checks the full reviewed source SHA against the dispatch commit, the official SDK pin, all 11 dependencies, and the extracted binary on each architecture. Each build requires its own qualification. Earlier runner results cover only their recorded source.
