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
import Testing

@testable import CIDRMCPAdapter

private func wire(_ json: String) -> Data { Data(json.utf8) }

private func call(_ id: Int) -> Data {
    wire(
        #"{"jsonrpc":"2.0","id":\#(id),"method":"tools/call","params":{"name":"cidr_inspect","arguments":{"job":\#(id)}}}"#
    )
}

private func cancel(_ id: Int) -> Data {
    wire(#"{"jsonrpc":"2.0","method":"notifications/cancelled","params":{"requestId":\#(id)}}"#)
}

private func read(_ iterator: inout AsyncThrowingStream<Data, any Error>.Iterator) async throws -> [String: Value] {
    let next = try await iterator.next()
    return try JSONDecoder().decode([String: Value].self, from: #require(next))
}

@Test(.timeLimit(.minutes(1))) func admissionPreservesRepliesAndFIFO() async throws {
    let pair = InMemoryTransport.makePair()
    let gate = PilotTransport(pair.server)
    let server = try await CIDRServer.make(logger: pair.server.logger)
    // Test-only suspension point. No deployed tool sends prompts or uses the network.
    await server.setHandler(for: CallTool.self) { params, context in
        let job = try #require(params.arguments?["job"]?.intValue)
        let answer = try await context.requestElicitation(message: "Job \(job)")
        return .init(content: [.text(answer.action.rawValue)])
    }
    try await pair.client.connect()
    try await server.start(transport: gate)
    var output = await pair.client.receive().makeAsyncIterator()
    try await pair.client.send(
        wire(
            """
            {"jsonrpc":"2.0","method":"initialize","id":0,"params":{"protocolVersion":"2025-11-25",
            "capabilities":{"elicitation":{}},"clientInfo":{"name":"test","version":"1"}}}
            """))
    let ready = try await read(&output)
    try #require(ready["result"]?.objectValue?["protocolVersion"] == .string("2025-11-25"))
    try await pair.client.send(wire(#"{"jsonrpc":"2.0","method":"notifications/initialized"}"#))
    for job in 1...4 { try await pair.client.send(call(job)) }
    var prompts: [String: Value] = [:]
    for _ in 1...4 {
        let prompt = try await read(&output)
        try #require(prompt["method"] == .string("elicitation/create"))
        let message = try #require(prompt["params"]?.objectValue?["message"]?.stringValue)
        prompts[message] = prompt["id"]
    }
    try #require(prompts.count == 4)
    for job in 5...13 { try await pair.client.send(call(job)) }
    let full = try await read(&output)
    #expect(full["id"] == .int(13))
    #expect(full["error"]?.objectValue?["code"] == .int(-32000))
    try await pair.client.send(cancel(10))
    try await pair.client.send(call(14))
    try await pair.client.send(wire(#"{"jsonrpc":"2.0","method":"ping","id":15}"#))
    let ping = try await read(&output)
    #expect(ping["id"] == .int(15))
    #expect(ping["error"]?.objectValue?["code"] == .int(-32000))

    // Leave three handlers blocked. Only a client response can unlock the fourth.
    var order = [5, 6, 7, 8, 9, 11, 12, 14]
    for job in [1] + order + [2, 3, 4] {
        let id = try #require(prompts["Job \(job)"])
        let reply = Value.object([
            "jsonrpc": .string("2.0"), "id": id, "result": .object(["action": .string("accept")]),
        ])
        try await pair.client.send(JSONEncoder().encode(reply))
        let response = try await read(&output)
        #expect(response["id"] == .int(job))
        #expect(response["result"] != nil)
        if !order.isEmpty {
            let current = order.removeFirst()
            let prompt = try await read(&output)
            try #require(prompt["params"]?.objectValue?["message"] == .string("Job \(current)"))
            prompts["Job \(current)"] = prompt["id"]
        }
    }
    try await pair.client.send(wire(#"{"jsonrpc":"2.0","method":"ping","id":16}"#))
    let recovered = try await read(&output)
    #expect(recovered["result"] == .object([:]))
    await server.stop()
    await pair.client.disconnect()
}

@Test(.timeLimit(.minutes(1))) func activeCancellationRetainsItsSlotUntilCompletion() async throws {
    let pair = InMemoryTransport.makePair()
    let gate = PilotTransport(pair.server)
    try await pair.client.connect()
    try await gate.connect()
    var admitted = await gate.receive().makeAsyncIterator()
    var output = await pair.client.receive().makeAsyncIterator()
    for id in 1...12 { try await pair.client.send(call(id)) }
    for id in 1...4 {
        let item = try await read(&admitted)
        #expect(item["id"] == .int(id))
    }
    try await pair.client.send(cancel(1))
    try await pair.client.send(call(1))
    let duplicate = try await read(&output)
    #expect(duplicate["error"]?.objectValue?["code"] == .int(-32600))
    #expect(duplicate["id"] == .int(1))
    #expect(await gate.isCancelled(.number(1)))
    try await pair.client.send(call(13))
    let full = try await read(&output)
    #expect(full["id"] == .int(13))
    #expect(full["error"]?.objectValue?["code"] == .int(-32000))
    try await gate.send(wire(#"{"jsonrpc":"2.0","id":1,"result":{}}"#))
    let next = try await read(&admitted)
    #expect(next["id"] == .int(5))
    try await gate.send(wire(#"{"jsonrpc":"2.0","id":2,"result":{}}"#))
    let visible = try await read(&output)
    #expect(visible["id"] == .int(2))
    await gate.disconnect()
    await pair.client.disconnect()
}

/// Deterministically stall writes without depending on the capacity of an OS pipe.
private actor StalledOutput: Transport {
    nonisolated let logger: Logger
    let base: InMemoryTransport
    let permit = AsyncStream<Void>.makeStream()

    init(_ base: InMemoryTransport) {
        self.base = base
        logger = base.logger
    }

    func connect() async throws { try await base.connect() }
    func disconnect() async {
        permit.continuation.finish()
        await base.disconnect()
    }
    func receive() async -> AsyncThrowingStream<Data, any Error> { await base.receive() }
    func allowHandshake() { permit.continuation.yield(()) }
    func resume() { permit.continuation.finish() }
    func send(_ data: Data, options: TransportSendOptions) async throws {
        for await _ in permit.stream { break }
        try await base.send(data, options: options)
    }
}

private func legacySession() async throws -> (PilotTransport, InMemoryTransport, StalledOutput) {
    let pair = InMemoryTransport.makePair()
    let blocker = StalledOutput(pair.server)
    let gate = PilotTransport(blocker)
    try await pair.client.connect()
    try await gate.connect()
    // The synthetic handshake precedes the controlled stall.
    var admitted = await gate.receive().makeAsyncIterator()
    try await pair.client.send(wire(#"{"jsonrpc":"2.0","method":"initialize","id":0}"#))
    _ = try await read(&admitted)
    let task = Task {
        try await gate.send(wire(#"{"jsonrpc":"2.0","id":0,"result":{"protocolVersion":"2025-03-26"}}"#))
    }
    await blocker.allowHandshake()
    try await task.value
    var results = await pair.client.receive().makeAsyncIterator()
    _ = try await read(&results)
    return (gate, pair.client, blocker)
}

@Test(.timeLimit(.minutes(1))) func stalledBatchRetainsIDsUntilDelivery() async throws {
    let (gate, peer, blocker) = try await legacySession()
    var requests = await gate.receive().makeAsyncIterator()
    var results = await peer.receive().makeAsyncIterator()
    try await peer.send(
        wire(
            """
            [{"jsonrpc":"2.0","method":"ping","id":17},
            {"jsonrpc":"2.0","method":"notifications/cancelled","params":{"requestId":17,"reason":123}}]
            """))
    _ = try await read(&requests)
    try await gate.send(wire(#"{"jsonrpc":"2.0","id":17,"result":{}}"#))
    try await peer.send(call(17))
    try await peer.send(call(18))
    let next = try await read(&requests)
    #expect(next["id"] == .int(18))
    await blocker.resume()
    let frame = try await results.next()
    let batch = try JSONDecoder().decode([[String: Value]].self, from: #require(frame))
    #expect(batch.first?["id"] == .int(17))
    let duplicate = try await read(&results)
    #expect(duplicate["id"] == .int(17))
    #expect(duplicate["error"]?.objectValue?["code"] == .int(-32600))
    await gate.disconnect()
    await peer.disconnect()
}

@Test(.timeLimit(.minutes(1))) func overloadReservesIDUntilControlReplyDelivery() async throws {
    try await verifyOverloadReservation(batched: false)
}

@Test(.timeLimit(.minutes(1))) func overloadReservesIDUntilBatchDelivery() async throws {
    try await verifyOverloadReservation(batched: true)
}

private func verifyOverloadReservation(batched: Bool) async throws {
    let (gate, peer, blocker) = try await legacySession()
    var requests = await gate.receive().makeAsyncIterator()
    var results = await peer.receive().makeAsyncIterator()
    for id in 1...12 { try await peer.send(call(id)) }
    for id in 1...4 {
        let request = try await read(&requests)
        try #require(request["id"] == .int(id))
    }

    // Request 13 is refused. Cancelling queued request 6 opens a slot,
    // but a second request 13 must not take it while its refusal is pending.
    let sequence = [call(13), cancel(6), call(13)]
    if batched {
        let items = sequence.map { String(decoding: $0, as: UTF8.self) }
        try await peer.send(wire("[" + items.joined(separator: ",") + "]"))
    } else {
        for frame in sequence { try await peer.send(frame) }
    }
    try await peer.send(call(13))  // Also check across the batch boundary.
    try await peer.send(call(14))
    // Wait until all admissions above have happened with the writer still blocked.
    let barrier = wire(#"{"jsonrpc":"2.0","method":"notifications/initialized"}"#)
    try await peer.send(barrier)
    let marker = try await read(&requests)
    try #require(marker["method"] == .string("notifications/initialized"))
    await blocker.resume()

    let replies: [[String: Value]]
    if batched {
        let frame = try await results.next()
        replies = try JSONDecoder().decode([[String: Value]].self, from: #require(frame))
    } else {
        replies = [try await read(&results), try await read(&results)]
    }
    #expect(replies.map { $0["id"] } == [.int(13), .int(13)])
    #expect(replies.map { $0["error"]?.objectValue?["code"] } == [.int(-32000), .int(-32600)])
    let duplicate = try await read(&results)
    #expect(duplicate["id"] == .int(13))
    #expect(duplicate["error"]?.objectValue?["code"] == .int(-32600))

    // The later control reply proves delivery of the refusal. Request 13
    // may now queue behind 14. Keep a sentinel so a leaked ID fails promptly.
    for id in [5, 7, 8, 9, 10, 11, 12] { try await peer.send(cancel(id)) }
    try await peer.send(call(13))
    try await peer.send(call(15))
    try await peer.send(barrier)
    _ = try await read(&requests)
    for (running, expected) in [(1, 14), (2, 13)] {
        try await gate.send(wire(#"{"jsonrpc":"2.0","id":\#(running),"result":{}}"#))
        let next = try await read(&requests)
        #expect(next["id"] == .int(expected))
    }
    await gate.disconnect()
    await peer.disconnect()
}

@Test(.timeLimit(.minutes(1))) func exhaustedControlQueueClosesOnBatchCompletion() async throws {
    let (gate, peer, _) = try await legacySession()
    var requests = await gate.receive().makeAsyncIterator()
    for _ in 1...64 { try await peer.send(wire("{")) }
    try await peer.send(wire(#"[{"jsonrpc":"2.0","method":"ping","id":17}]"#))
    let admitted = try await read(&requests)
    #expect(admitted["id"] == .int(17))
    let reply = wire(#"{"jsonrpc":"2.0","id":17,"result":{}}"#)
    do {
        try await gate.send(reply)
        Issue.record("Expected terminal control queue exhaustion")
    } catch StdioFailure.queueLimit {}
    #expect(await gate.failed)
    // A second send from the SDK must not consume the batch twice.
    do {
        try await gate.send(reply)
        Issue.record("A retry succeeded on a failed session")
    } catch MCPError.connectionClosed {}
    await gate.disconnect()
    await peer.disconnect()
}
