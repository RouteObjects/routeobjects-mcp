# Bundled CIPS guide

The server exposes one static Markdown resource:

```text
routeobjects://routeobjects-mcp/guides/cips-v1
```

Its content is compiled into `CIDRMCPAdapter` from `CIPSGuide.swift`. Installation
still needs only the executable. Reading the guide performs no file lookup, DNS
resolution or download. Unknown URIs are rejected; the URI is an identifier, not
a general fetch endpoint.

The guide is an application explanation based on Craig A. Munro, RouteObjects,
**Contextual IP Prefix Semantics**, [draft-munro-cips-00, 3 October 2026](https://www.ietf.org/archive/id/draft-munro-cips-00.html).
That Internet-Draft is work in progress, with intended Informational status; it is
not an RFC, IETF standard or evidence of IETF consensus. This guide uses the
published revision 00, not an unpublished working draft, and does not claim
complete CIPS support. Guide revision `v1` is independent of domain-envelope
`schemaVersion: "1"`.

## Meaning before calculation

`192.0.2.129/24` with `kind: "address_with_prefix"` retains the complete address and
length and separately reports `192.0.2.0/24`. With `kind: "network"`, the same text
fails canonical validation unless the caller explicitly selects
`networkMode: "normalize"`. Clearing non-prefix bits in a prefix-typed field is
canonicalization; replacing an address with its containing network is a projection
that loses address identity. Slash notation alone does not decide the field's
meaning, even when its trailing bits happen to be zero.

The guide also explains whole-network containment, exact cardinalities rather
than usable-host counts, adjacency, and minimal interval covers. Address-set
calculations do not establish routing-policy equivalence, ROA validity,
reachability or permission to access a device. Prefix selectors and operational
context such as VRFs, authority and validity periods remain outside these tools.

## MCP surface

Legacy initialization advertises `resources` with `subscribe: false` and
`listChanged: false`. Discovery under 2026-07-28 returns `resources: {}`,
which leaves both capabilities disabled.
The resource is immutable for the running binary. There are no subscriptions,
resource templates, prompts or additional calculation tools.

```json
{"jsonrpc":"2.0","id":2,"method":"resources/list"}
{"jsonrpc":"2.0","id":3,"method":"resources/read","params":{"uri":"routeobjects://routeobjects-mcp/guides/cips-v1"}}
```

Use these examples after legacy initialization. For 2026-07-28, supply the
protocol version and client capabilities in the request metadata. Each read
returns one `text/markdown` item. Listing reports its UTF-8 byte size.

| Request | Legacy result | 2026-07-28 result |
| --- | --- | --- |
| Unknown resource URI | `-32002` | `-32602` with the requested URI in `error.data.uri` |
| Invalid read parameters or unknown list cursor | `-32602` | `-32602` |
| Resource template list | Empty | Empty |

The error message omits the supplied URI. The adapter disables subscription
streams in Swift SDK 1.0.0. The immutable guide never sends change events.
The resource uses the existing request, batch and transport bounds. Eight
ordinary-ID reads fit one legacy batch frame. Unusually large correlation IDs
remain subject to the complete-frame bound. The server never truncates the guide.

## Client behavior and unchanged contracts

The four tool names, input/output schemas, annotations, domain envelopes, error
codes and deterministic operations are unchanged. Each call still returns one
complete JSON text representation equivalent to `structuredContent`; guide text
is not appended to results. Essential semantic instructions are repeated in the
short tool descriptions, within the pinned OpenClaw catalog's 1,200-character
description limit.

MCP hosts choose when to read resources and whether to include them in model
context. Resource advertisement is not proof that an agent has read the guide.
NetClaw's unchanged helper supports tool discovery/calls; its skill therefore
contains the essential rules independently and treats resource access as optional.
Inspector can browse the guide directly. A future model-driven evaluation should
measure tool-kind selection and interpretation rather than assuming that adding
documentation changes reasoning behavior.

The stdio tests cover four legacy revisions and the July 2026 request format.
Only 2024-11-05 and 2025-03-26 accept protocol batches. The 2025-06-18,
2025-11-25 and 2026-07-28 paths reject them. See [current verification
instructions](Swift-SDK-1.0.md#verification) and the [historical pilot
results](CIPS-Guide-Verification.md). These targeted tests cover the guide and
its clients. Full MCP conformance remains a separate qualification.
