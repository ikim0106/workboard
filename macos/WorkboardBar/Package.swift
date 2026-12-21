// swift-tools-version:5.9
import PackageDescription

let package = Package(
    name: "WorkboardBar",
    platforms: [.macOS(.v14)],
    targets: [
        .executableTarget(name: "WorkboardBar", path: "Sources/WorkboardBar")
    ]
)
