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

#if canImport(Darwin)
    import Darwin
#elseif canImport(Glibc)
    import Glibc
#else
    import Musl
#endif

public enum CommandLineServer {
    public static func run() async {
        let arguments = Array(CommandLine.arguments.dropFirst())
        if arguments == ["--version"] {
            print("\(BuildInfo.name) \(BuildInfo.version)")
            return
        }
        if arguments == ["--help"] || arguments == ["-h"] {
            print(
                """
                routeobjects-mcp 0.1.0
                Usage: routeobjects-mcp [--stdio | --help | --version]
                Four deterministic CIDR tools over local MCP stdio.
                Server mode reserves stdout for JSON-RPC; diagnostics are JSON lines on stderr.
                Uses the official MCP Swift SDK 1.0.0.
                """)
            return
        }
        signal(SIGPIPE, SIG_IGN)
        guard let sink = try? JSONLogSink() else { exit(1) }
        sink.start()
        LoggingSystem.bootstrap { JSONLogHandler(label: $0, sink: sink) }
        let logger = Logger(label: BuildInfo.name)
        guard arguments.isEmpty || arguments == ["--stdio"] else {
            logger.error("invalid_command_line")
            await sink.finish()
            exit(64)
        }
        let transport = BoundedStdioTransport(logger: Logger(label: "mcp.transport"))
        let session = PilotTransport(transport)
        do {
            let server = try await CIDRServer.make(logger: logger) { id in await session.isCancelled(id) }
            try await serve(
                signals: TerminationSignalBridge(),
                start: {
                    try await server.start(transport: session)
                    logger.info(
                        "server_started",
                        metadata: [
                            "version": .string(BuildInfo.version), "sdkBaseline": .string(BuildInfo.sdkBaseline),
                        ])
                },
                waitUntilCompleted: { try await server.waitUntilFinished() },
                waitUntilInputClosed: { await transport.waitUntilInputClosed() },
                stop: {
                    // Release blocked I/O before awaiting SDK task cleanup.
                    await session.disconnect()
                    await server.stop()
                })
            let sessionFailed = await session.failed
            if await transport.terminalFailure != nil || sessionFailed {
                logger.error("transport_failed")
                await sink.finish()
                exit(1)
            }
            logger.info("server_stopped")
            await sink.finish()
        } catch {
            logger.error("server_failed")
            await session.disconnect()
            await sink.finish()
            exit(1)
        }
    }

    /// Coordinates startup and shutdown without tying signal ownership to stream lifetime.
    /// Internal closures let tests hold startup/cleanup at explicit suspension points.
    static func serve(
        signals: TerminationSignalBridge,
        start: @escaping @Sendable () async throws -> Void,
        waitUntilCompleted: @escaping @Sendable () async throws -> Void,
        waitUntilInputClosed: @escaping @Sendable () async -> Void,
        stop: @escaping @Sendable () async -> Void
    ) async throws {
        let outcome = await withTaskGroup(of: Result<Void, any Error>.self) { group in
            group.addTask {
                do {
                    try Task.checkCancellation()
                    try await signals.start()
                    try await start()
                    try await waitUntilCompleted()
                    return .success(())
                } catch { return .failure(error) }
            }
            group.addTask {
                for await _ in signals.events { break }
                return .success(())
            }
            group.addTask {
                await waitUntilInputClosed()
                return .success(())
            }
            let outcome = await group.next() ?? .success(())
            // Keep the deadline alive through child-task joins, including startup that
            // ignores cancellation. Requesting cancellation is not completed teardown.
            let shutdownDeadline = Task {
                do { try await Task.sleep(for: .seconds(5)) } catch { return }
                exit(70)
            }
            group.cancelAll()
            await stop()
            await signals.stop()
            while await group.next() != nil {}
            shutdownDeadline.cancel()
            return outcome
        }
        try outcome.get()
        try Task.checkCancellation()
    }
}
