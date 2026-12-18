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

import Foundation
import Logging
import MCP

/// Application policy for one local stdio session. The SDK still owns protocol
/// negotiation, method dispatch, validation and encoding of tool results.
actor PilotTransport: Transport {
    nonisolated let logger: Logger
    private let base: any Transport
    private let channel = AsyncThrowingStream<Data, any Error>.makeStream(bufferingPolicy: .bufferingOldest(64))
    private var reader: Task<Void, Never>?
    private var writer: Task<Void, Never>?
    private var controls: [(data: Data, reserved: Set<ID>)] = []
    private var reserved: Set<ID> = []
    private var cleanup: Task<Void, Never>?
    private(set) var failed = false
    private var closed = false
    private var negotiatedVersion: String?

    // References never leave this actor. A batch holds at most eight responses.
    private final class Batch {
        var remaining = 0
        var ids: Set<ID> = []
        var replies: [Value] = []
    }

    private struct Request {
        let id: ID
        let method: String
        let data: Data
        let batch: Batch?
        var cancelled = false
    }

    private var active: [ID: Request] = [:]
    private var waiting: [Request] = []

    init(_ base: any Transport) {
        self.base = base
        self.logger = base.logger
    }

    func connect() async throws {
        guard !closed else { throw MCPError.connectionClosed }
        try await base.connect()
        guard !closed else { throw MCPError.connectionClosed }
        reader = Task { await readFrames() }
    }

    func receive() -> AsyncThrowingStream<Data, any Error> { channel.stream }

    func disconnect() async {
        close()
        await cleanup?.value
    }

    // A failed submission must be terminal. The SDK can try to send an error
    // after a failed send, so invalidate the session before the first suspension.
    private func close(_ error: (any Error)? = nil) {
        guard !closed else { return }
        closed = true
        failed = error != nil
        reader?.cancel()
        writer?.cancel()
        channel.continuation.finish(throwing: error)
        waiting.removeAll()
        active.removeAll()
        controls.removeAll()
        reserved.removeAll()
        cleanup = Task { [base, reader, writer] in
            await base.disconnect()
            await reader?.value
            await writer?.value
        }
    }

    private func readFrames() async {
        do {
            for try await frame in await base.receive() {
                guard !closed else { return }
                let message: Value
                do {
                    message = try JSONDecoder().decode(Value.self, from: frame)
                } catch {
                    try enqueue(Self.error(-32700, "Parse error"))
                    continue
                }
                if case .array(let items) = message {
                    try admitBatch(items)
                } else {
                    try admit(message, batch: nil)
                }
            }
            channel.continuation.finish()
        } catch {
            close(error)
        }
    }

    private func admitBatch(_ items: [Value]) throws {
        guard !items.isEmpty else {
            try enqueue(Self.error(-32600, "Empty batch"))
            return
        }
        let allowed =
            ["2024-11-05", "2025-03-26"].contains(negotiatedVersion ?? "")
            && items.allSatisfy { item in
                // A member may repeat the handshake version, but cannot switch protocols.
                let metadata = item.objectValue?["params"]?.objectValue?["_meta"]?.objectValue
                guard let marker = metadata?["io.modelcontextprotocol/protocolVersion"] else { return true }
                return marker.stringValue == negotiatedVersion
            }
        guard allowed, items.count <= 8 else {
            if items.contains(where: { !Self.isOneWay($0) }) {
                try enqueue(
                    allowed
                        ? Self.error(-32000, "Batch item limit exceeded")
                        : Self.error(-32600, "Batch requires a batch-capable protocol"))
            }
            return
        }
        let batch = Batch()
        batch.remaining = items.count
        for item in items { try admit(item, batch: batch) }
    }

    private static func isOneWay(_ value: Value) -> Bool {
        guard let item = value.objectValue, item["jsonrpc"] == .string("2.0") else { return false }
        if item["method"] == nil { return item["result"] != nil || item["error"] != nil }
        return item["method"]?.stringValue != nil && item["id"] == nil && item["result"] == nil && item["error"] == nil
    }

    private static func id(_ value: Value?) -> ID? {
        switch value {
        case .int(let number): .number(number)
        case .string(let string): .string(string)
        default: nil
        }
    }

    private func admit(_ value: Value, batch: Batch?) throws {
        guard let item = value.objectValue, item["jsonrpc"] == .string("2.0") else {
            try complete(Self.error(-32600, "Invalid request"), batch)
            return
        }
        if Self.isOneWay(value) {
            if item["method"] == .string("notifications/cancelled") {
                if let params = item["params"],
                    let cancellation = try? JSONDecoder().decode(
                        CancelledNotification.Parameters.self, from: Self.encode(params)),
                    let id = cancellation.requestID
                {
                    try cancel(id)
                }
            } else {
                // Responses and notifications never wait for a handler slot.
                try forward(Self.encode(value))
            }
            try complete(nil, batch)
            return
        }
        guard let id = Self.id(item["id"]), let method = item["method"]?.stringValue,
            item["result"] == nil, item["error"] == nil
        else {
            try complete(Self.error(-32600, "Invalid request"), batch)
            return
        }
        guard reserved.insert(id).inserted else {
            try complete(Self.error(-32600, "Duplicate outstanding request ID", id: item["id"]), batch)
            return
        }
        // Only the first request owns the ID. Even an overload refusal keeps
        // its reservation until the writer delivers that frame or batch.
        batch?.ids.insert(id)
        guard active.count < 4 || waiting.count < 8 else {
            let refusal = Self.error(-32000, "Request capacity exceeded", id: item["id"])
            if let batch {
                try complete(refusal, batch)
            } else {
                try enqueue(refusal, ids: [id])
            }
            return
        }
        let request = Request(id: id, method: method, data: try Self.encode(value), batch: batch)
        if active.count < 4 { try start(request) } else { waiting.append(request) }
    }

    private func start(_ request: Request) throws {
        active[request.id] = request
        try forward(request.data)
    }

    private func forward(_ data: Data) throws {
        guard case .enqueued = channel.continuation.yield(data) else { throw StdioFailure.queueLimit }
    }

    // These four synchronous tools never call a peer. Keep an active request's
    // slot until the SDK actually returns, even when its reply must be suppressed.
    private func cancel(_ id: ID) throws {
        if let index = waiting.firstIndex(where: { $0.id == id && $0.method != "initialize" }) {
            let request = waiting.remove(at: index)
            reserved.remove(id)
            request.batch?.ids.remove(id)
            try complete(nil, request.batch)
        } else if active[id]?.method != "initialize" {
            active[id]?.cancelled = true
        }
    }

    func isCancelled(_ id: ID) -> Bool { closed || active[id]?.cancelled == true }

    func send(_ data: Data, options: TransportSendOptions) async throws {
        guard !closed else { throw MCPError.connectionClosed }
        do {
            try await deliver(data, options: options)
        } catch {
            close(error)
            throw error
        }
    }

    private func deliver(_ data: Data, options: TransportSendOptions) async throws {
        let message = try JSONDecoder().decode(Value.self, from: data)
        guard var reply = message.objectValue, reply["method"] == nil,
            let id = Self.id(reply["id"]), let request = active[id]
        else {
            try await base.send(data, options: options)
            return
        }
        if var result = reply["result"]?.objectValue {
            if request.method == "initialize" {
                negotiatedVersion = result["protocolVersion"]?.stringValue
                // SDK 1.0 omits false defaults. Preserve the pilot's explicit wire values.
                if var capabilities = result["capabilities"]?.objectValue {
                    capabilities["resources"] = .object(["subscribe": .bool(false), "listChanged": .bool(false)])
                    capabilities["tools"] = .object(["listChanged": .bool(false)])
                    result["capabilities"] = .object(capabilities)
                }
            } else if request.method == "tools/call", result["isError"] == nil {
                result["isError"] = .bool(false)
            }
            reply["result"] = .object(result)
        }
        if let batch = request.batch {
            try complete(request.cancelled ? nil : .object(reply), batch)
        } else {
            if !request.cancelled { try await base.send(Self.bounded(.object(reply)), options: options) }
            reserved.remove(id)
        }
        active[id] = nil
        if !closed, !waiting.isEmpty { try start(waiting.removeFirst()) }
    }

    private func complete(_ reply: Value?, _ batch: Batch?) throws {
        guard let batch else {
            if let reply { try enqueue(reply) }
            return
        }
        if let reply { batch.replies.append(reply) }
        batch.remaining -= 1
        if batch.remaining == 0 {
            if batch.replies.isEmpty {
                reserved.subtract(batch.ids)
            } else {
                // Release execution slots individually, but reserve the IDs
                // through delivery of the complete batch to the peer.
                try enqueue(.array(batch.replies), ids: batch.ids)
            }
        }
    }

    private static func error(_ code: Int, _ message: String, id: Value? = nil) -> Value {
        .object([
            "jsonrpc": .string("2.0"), "id": id ?? .null,
            "error": .object(["code": .int(code), "message": .string(message)]),
        ])
    }

    private static func encode(_ value: Value) throws -> Data {
        let encoder = JSONEncoder()
        encoder.outputFormatting = [.withoutEscapingSlashes]
        return try encoder.encode(value)
    }

    private static func bounded(_ value: Value) throws -> Data {
        let data = try encode(value)
        if data.count < BoundedStdioTransport.maximumOutputBytes { return data }
        func failure(_ item: Value) -> Value {
            error(-32000, "Response byte limit exceeded", id: item.objectValue?["id"])
        }
        if case .array(let replies) = value { return try encode(.array(replies.map(failure))) }
        return try encode(failure(value))
    }

    // One writer for local errors and complete batches keeps input responsive
    // under backpressure without spawning one task per rejected request.
    private func enqueue(_ value: Value, ids: Set<ID> = []) throws {
        guard controls.count < 64 else { throw StdioFailure.queueLimit }
        controls.append((try Self.bounded(value), ids))
        if writer == nil { writer = Task { await drain() } }
    }

    private func drain() async {
        defer { writer = nil }
        do {
            while !closed, let frame = controls.first {
                try await base.send(frame.data)
                if !closed {
                    reserved.subtract(frame.reserved)
                    controls.removeFirst()
                }
            }
        } catch {
            close(error)
        }
    }
}
