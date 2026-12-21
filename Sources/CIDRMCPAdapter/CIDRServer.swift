//===----------------------------------------------------------------------===//
//
// This source file is part of the routeobjects-mcp project.
//
// Copyright (c) 2026 Craig A. Munro
//
// Licensed under the Apache License, Version 2.0.
// See the LICENSE file for details.
//
// SPDX-License-Identifier: Apache-2.0
//
//===----------------------------------------------------------------------===//

import CIDRToolCore
import Foundation
import Logging
import MCP

public enum CIDRServer {
    public static func make(
        logger: Logger,
        isCancelled: @escaping @Sendable (MCP.ID) async -> Bool = { _ in false }
    ) async throws -> Server {
        let server = Server(
            name: BuildInfo.name, version: BuildInfo.version,
            // Essential semantics accompany discovery; reading the optional guide is not required for correctness.
            instructions:
                "Deterministic IPv4/IPv6 calculations. Choose address, address_with_prefix, or network from the caller's declared meaning, not slash notation alone. Preserve contextual host bits; normalize a network only when requested. Counts describe total address coverage, not usable hosts. Containment and range covers do not establish routing policy, reachability or authorization. No DNS or network access. Optional CIPS guide: \(CIPSGuide.uri), based on draft-munro-cips-00 (work in progress).",
            capabilities: .init(
                resources: .init(subscribe: false, listChanged: false), tools: .init(listChanged: false)),
            // Admission releases a slot on a terminal reply. This fixed catalog has no event streams.
            configuration: .init(isStrict: true, maximumSubscriptionStreams: 0))
        // A fixed in-binary resource preserves single-executable installation and never resolves arbitrary URIs.
        let guide = Resource(
            name: CIPSGuide.name, uri: CIPSGuide.uri, title: CIPSGuide.title,
            description: CIPSGuide.description, mimeType: "text/markdown", size: CIPSGuide.text.utf8.count)
        await server.setHandler(for: ListResources.self) { parameters, _ in
            guard parameters.cursor == nil else { throw MCPError.invalidParams("Unknown resource cursor.") }
            return .init(resources: [guide])
        }
        await server.setHandler(for: ListResourceTemplates.self) { parameters, _ in
            guard parameters.cursor == nil else { throw MCPError.invalidParams("Unknown resource-template cursor.") }
            return .init(templates: [])
        }
        await server.setHandler(for: ReadResource.self) { parameters, context in
            guard parameters.uri == CIPSGuide.uri else {
                if context.isStateless {
                    throw MCPError.resourceNotFound(uri: parameters.uri, message: "Resource not found.")
                }
                throw MCPError.serverError(code: -32002, message: "Resource not found.")
            }
            return .init(contents: [.text(CIPSGuide.text, uri: CIPSGuide.uri, mimeType: "text/markdown")])
        }
        let tools = try CIDRTool.allCases.map { tool in
            Tool(
                name: tool.rawValue, description: tool.description,
                inputSchema: try sdkValue(CIDRToolSchemas.inputSchema(for: tool)),
                title: tool.title, annotations: .init(
                    readOnlyHint: true, destructiveHint: false, idempotentHint: true, openWorldHint: false),
                outputSchema: try sdkValue(CIDRToolSchemas.outputSchema(for: tool)))
        }
        await server.setHandler(for: ListTools.self) { parameters, _ in
            guard parameters.cursor == nil else { throw MCPError.invalidParams("Unknown tool cursor.") }
            return .init(tools: tools)
        }
        await server.setHandler(for: CallTool.self) { parameters, context in
            // Unknown caller-controlled names are excluded from logs, including error diagnostics.
            guard let tool = CIDRTool(rawValue: parameters.name) else {
                throw MCPError.invalidParams("Unknown tool.")
            }
            let clock = ContinuousClock()
            let start = clock.now
            do {
                try Task.checkCancellation()
                if await isCancelled(context.requestID) { throw MCPError.internalError("Request cancelled.") }
                let arguments = try JSONDecoder().decode(
                    JSONValue.self, from: JSONEncoder().encode(parameters.arguments ?? [:]))
                let envelope = try CIDRToolCore.execute(tool: tool.rawValue, arguments: arguments)
                try Task.checkCancellation()
                if await isCancelled(context.requestID) { throw MCPError.internalError("Request cancelled.") }
                let result = try result(envelope)
                let elapsed = start.duration(to: clock.now).components
                let milliseconds = elapsed.seconds * 1000 + elapsed.attoseconds / 1_000_000_000_000_000
                logger.info(
                    "tool_completed",
                    metadata: [
                        "tool": .string(tool.rawValue), "durationMs": .string(String(milliseconds)),
                        "errorCode": .string(envelope["error"]?["code"]?.stringValue ?? "none"),
                    ])
                return result
            } catch let error as ToolInputError {
                throw MCPError.invalidParams(error.message)
            }
        }
        return server
    }

    static func sdkValue(_ value: JSONValue) throws -> MCP.Value {
        try JSONDecoder().decode(MCP.Value.self, from: JSONEncoder().encode(value))
    }

    /// Both wire representations originate from exactly the same domain envelope.
    static func result(_ envelope: JSONValue) throws -> CallTool.Result {
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.sortedKeys, .withoutEscapingSlashes]
        let data = try encoder.encode(envelope)
        return CallTool.Result(
            content: [.text(String(decoding: data, as: UTF8.self))],
            structuredContent: Optional.some(try JSONDecoder().decode(MCP.Value.self, from: data)),
            isError: envelope["error"] != .null)
    }
}
