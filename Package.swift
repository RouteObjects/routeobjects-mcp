// swift-tools-version: 6.2.3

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
import PackageDescription

precondition(ProcessInfo.processInfo.environment["ROUTEOBJECTS_MCP_SDK_PATH"] == nil, "Pinned SDK selection rejects local SDK overrides.")

let package = Package(
    name: "routeobjects-mcp",
    platforms: [.macOS(.v15)],
    products: [.executable(name: "routeobjects-mcp", targets: ["RouteObjectsMCP"])],
    dependencies: [
        .package(url: "https://github.com/RouteObjects/swift-cidr.git", exact: "0.8.1"),
        .package(url: "https://github.com/modelcontextprotocol/swift-sdk.git", exact: "1.0.0"),
        .package(url: "https://github.com/apple/swift-log.git", exact: "1.6.2"),
        .package(url: "https://github.com/apple/swift-system.git", exact: "1.4.0"),
    ],
    targets: [
        .target(name: "CIDRToolCore", dependencies: [.product(name: "CIDR", package: "swift-cidr")]),
        .target(
            name: "CIDRMCPAdapter",
            dependencies: [
                "CIDRToolCore", .product(name: "MCP", package: "swift-sdk"),
                .product(name: "Logging", package: "swift-log"),
                .product(name: "SystemPackage", package: "swift-system"),
            ]),
        .executableTarget(name: "RouteObjectsMCP", dependencies: ["CIDRMCPAdapter"]),
        .testTarget(name: "CIDRToolCoreTests", dependencies: ["CIDRToolCore"]),
        .testTarget(
            name: "CIDRMCPAdapterTests",
            dependencies: ["CIDRMCPAdapter", "CIDRToolCore", .product(name: "MCP", package: "swift-sdk")]),
    ],
    swiftLanguageModes: [.v6]
)
