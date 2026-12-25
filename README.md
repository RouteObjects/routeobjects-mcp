<h1 align="left">
  <img src="Docs/Assets/routeobjects-mcp.png" alt="routeobjects-mcp icon" width="75" height="75" valign="middle">
  &nbsp;routeobjects-mcp
</h1>

RouteObjects MCP provides explicit networking operations for AI agents. The initial pilot offers four local, deterministic IPv4/IPv6 tools backed by [`swift-cidr`](https://github.com/RouteObjects/swift-cidr). It keeps bare addresses, addresses carrying prefix context, and canonical networks distinct. Additional RouteObjects capabilities will be introduced through separately defined tool contracts.

## Foundational principle

> **Probabilistic reasoning, deterministic network engineering, and human authority.**

An AI agent can interpret a question and explain the result. RouteObjects MCP
performs the calculation from explicit inputs. The network operator sets the
intent and decides how to act.

For example, `cidr_contains` can determine whether an IP address falls within
a network. The operator decides whether to allow traffic from that address.

## Pilot status

**Experimental 0.1.0 pilot.** This checkout selects the [official MCP Swift SDK 1.0.0](https://github.com/modelcontextprotocol/swift-sdk/releases/tag/1.0.0) at [`b91d1f0`](https://github.com/modelcontextprotocol/swift-sdk/commit/b91d1f08f156dafb5028e59f652b02a2ead029fa). The [migration notes](Docs/Swift-SDK-1.0.md) describe stdio admission, legacy negotiation and stateless July 2026 requests. The four tools, result envelopes and offline guide retain their pilot contracts.

The [previous distribution plan](Docs/Pilot-Distribution.md) and [published-pin verification](Docs/Publication-Preparation.md#published-sdk-pin-verification) cover application `8595fae`, built against the 0.12.1-based maintenance fork. Those hashes and native archive results apply only to that build. See [repository releases](https://github.com/RouteObjects/routeobjects-mcp/releases) for published artifacts.

## Tools

| Tool | Purpose |
|---|---|
| `cidr_inspect` | Inspect an address, address with prefix context, or network; normalize host bits only when requested. |
| `cidr_contains` | Test address membership or containment of an entire network. |
| `cidr_relation` | Compare aligned networks for equality, containment, overlap and adjacency. |
| `cidr_summarize_range` | Compute a minimal inclusive range cover without enumerating addresses. |

All tools are read-only, deterministic and offline. They accept IP literals; they do not resolve hostnames or connect to devices. Counts are exact decimal strings, including IPv6 `/0`. See [CONTRACTS.md](CONTRACTS.md) for the public contract. Tools return one domain envelope as both `structuredContent` and complete JSON text for older clients.

## Bundled CIPS guide

The executable includes an offline Markdown resource at
`routeobjects://routeobjects-mcp/guides/cips-v1`, based on Craig A. Munro's
[draft-munro-cips-00](https://www.ietf.org/archive/id/draft-munro-cips-00.html)
(3 October 2026). The draft is work in progress, not an IETF standard.
The guide explains the semantic choices behind the four tools; it adds no
calculation tool and changes no input schema or result contract.

Resource-aware clients can discover it with `resources/list` and retrieve it with
`resources/read`. Hosts control whether resource text enters model context, so
essential guidance also appears in tool descriptions and the NetClaw skill.
See [CIPS guide integration](Docs/CIPS-Guide.md) for examples and compatibility.

## Local development

Requires Swift tools 6.2.3 or later, Swift language mode 6 and macOS 15 or glibc Linux. SwiftPM fetches the official SDK. Python runs the build and verification scripts. The schema validator is test-only.

```sh
./Scripts/configure-pilot.sh
python3 Scripts/verify-dependencies.py
python3 Scripts/build-pilot.py test
python3 Scripts/build-pilot.py test --configuration release
python3 Scripts/build-pilot.py build --configuration release
.build/release/routeobjects-mcp --version
```

`Scripts/verify-dependencies.py` checks the 11 dependency pins and verifies the SDK release and lockfiles against `SDKSelection.json`. Before and after compilation and during packaging it verifies each checkout's revision, clean status, file contents and Git modes. Keep generated and ignored files outside the dependency checkouts. The build requires locked resolution and rejects local SDK overrides. Use a fresh checkout with `ROUTEOBJECTS_MCP_SDK_PATH` unset. The SDK-independent `CIDRToolCore` owns calculations. `CIDRMCPAdapter` owns schemas, SDK conversion, admission, bounded stdio and session lifecycle.

Run the independent subprocess and schema checks with the built executable.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r Tests/Compatibility/requirements.txt
.venv/bin/python Tests/Compatibility/test_stdio.py --binary .build/release/routeobjects-mcp
.venv/bin/python Tests/Compatibility/test_modern.py --binary .build/release/routeobjects-mcp
```

These checks cover application behavior for four legacy protocol revisions and 2026-07-28 over stdio. The SDK's Tier 1 status applies to the SDK. This project makes no claim of independent MCP conformance certification.

The [publication-review corrections](Docs/Review-Corrections.md) cover malformed
tool parameters, mixed legacy batches, SDK startup ownership and archive provenance.
The four tool definitions and result contracts are unchanged.

## Running

Use an absolute executable path in your MCP client:

```json
{"mcpServers":{"routeobjects-mcp":{"command":"/absolute/path/routeobjects-mcp","args":[]}}}
```

No arguments (or `--stdio`) starts the server. `--help` and `--version` are human-facing commands. In server mode stdout contains only newline-delimited JSON-RPC. Diagnostics are bounded JSON lines on stderr; ordinary logs omit raw arguments, addresses, results and SDK message text.

The pilot limits arguments to 8 KiB, inbound frames to 16 KiB, complete outbound frames to 64 KiB including LF, executing requests to 4, queued requests to 8, protocol batches to 8 items and returned CIDRs to 256. A stalled writer is closed after 5 seconds without progress. Cancellation notifications remain available under request saturation. Up to 64 bounded error or aggregate batch replies (including the active write) use a separate writer queue so an overload reply cannot block cancellation reception; exhausting this queue closes the connection. An incomplete output frame causes connection termination before any later frame can be written. A full range cover is never truncated.

The application logger keeps at most 64 records of at most 512 bytes including LF. It drops whole queued diagnostics under pressure and stops its sink after a 100 ms blocked write; MCP output and shutdown do not depend on a stderr reader.

## NetClaw

The experimental local integration is opt-in under component `routeobjects`, server `routeobjects-mcp`, and executable override `ROUTEOBJECTS_MCP_BIN`. It preserves the existing subnet calculator and existing profile defaults. The installer requires a locally supplied executable with an explicit SHA-256 and expected version, then copies it into an installation-owned location. It does not install Swift or system packages. See [NetClaw integration](Docs/NetClaw.md).

## Distribution and license

Apache-2.0. Third-party licenses and source revisions accompany every prepared archive. The original four maintenance-fork archives have historical native evidence for macOS ARM64 on 15.8.2, macOS x86-64 on 15.7.9, Linux ARM64 on Ubuntu 24.04 and Linux x86-64 on Ubuntu 24.04.5. macOS 15 remains the minimum; exact 15.0 execution is not claimed. The original macOS CI archives and qualified Linux archives are identified by hash in the [distribution plan](Docs/Pilot-Distribution.md), with complete boundaries in [published-source qualification](Docs/Published-Source-Qualification.md). The selection identifies exact qualified bytes; the installer does not download them automatically. Native Windows, musl, WSL2, protected Hermes, HTTP hosting and MCPB remain outside this pilot.

After configuring the selected SDK, build an executable with `python3 Scripts/build-pilot.py build --configuration release`
before packaging it. A successful explicit build writes a sibling
`routeobjects-mcp.build-receipt.json`; `Scripts/archive-pilot.py` requires that receipt
and verifies the executable, compiled inputs, SDK revision, dependency locks and
target. A copied executable can use `--receipt /path/to/its/receipt.json`. Receipts
are unsigned integrity records, not signatures. Post-build stripping, signing or other
modification of receipted bytes is rejected; post-build transformations need a separately
defined provenance step before they can be distributed. The selected, already qualified archives retain their original
`releaseReady: false` packaging metadata. That immutable field records their
build-time candidate status, not live publication or approval state. No
repackaging or rebuild is needed merely to update documentation. A later change to binary
bytes would need its own matching provenance and qualification.

### Packaging for NetClaw on Linux x86-64

Use the opt-in size profile with Swift 6.4.4 and LLD on Ubuntu 24.04 x86-64.
Start in a configured checkout. Choose a fresh output directory for each archive.

```sh
python3 Scripts/build-pilot.py build --configuration release \
  --static-swift-stdlib --linker-strip-all --netclaw-linux-size
python3 Scripts/archive-pilot.py --platform linux-x86_64 --execution native \
  --binary .build/release/routeobjects-mcp --netclaw --output artifacts/netclaw
```

The size profile optimizes for code size, removes unreachable sections, folds
identical functions when safe and limits the executable's dynamic exports.
[LLD retains metadata referenced by start/stop symbols](https://lld.llvm.org/ELF/start-stop-gc.html)
and packs relative relocations. Keep `-z nostart-stop-gc` when linking this
profile. Verify actual MCP requests as well as `--version`. This build needs a
glibc loader supporting packed relocations and the system libraries listed by
`ldd`, including libcurl. The Swift standard library is linked statically.
The Ubuntu 24.04 x86-64 candidate built with Swift 6.4.4 references
`GLIBC_2.38` and `GLIBC_ABI_DT_RELR`. Check the version requirements of
each build with `readelf --version-info` before deploying to another host.
Build Linux distribution candidates under a neutral path outside a user
home directory. Stripped binaries can still contain source paths from
C and C++ dependencies.
Use ordinary builds on other targets.

The driver records the compiler and linker options. On macOS the Release
build omits the linker debug map to avoid embedding local paths. Packaging
clears owner and group names and sets portable file permissions. Review
each archive for local paths and identifying metadata before publication.

The `--netclaw` archive
check rejects extracted executables above 67,108,864 bytes. It also verifies
the archived bytes against the build receipt. Distribute the dependency
licenses and the checksummed [third-party notices](ThirdPartyNotices/README.md)
with the binary. Test the extracted binary with the intended installer before
pinning its SHA-256. Earlier archive checksums apply only to the original builds.

## Review tooling

The review bundler requires an explicit reviewed path/hash/mode manifest and a
fresh output directory. It does not discover a publication allowlist from Git
status, stage files, or include excluded posting documents. SDK full-tree
validation is separate from its changed-file patch.

```sh
python3 Scripts/make-review-bundle.py --manifest /absolute/reviewed-manifest.json --output /absolute/fresh-review-directory
python3 -m unittest discover -s Tests/Packaging -v
```

The manifest is review input, not part of the distributed product. Keep private
review material outside public repositories.
