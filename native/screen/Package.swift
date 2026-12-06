// swift-tools-version:5.9
import PackageDescription

let package = Package(
    name: "secondchair-screen",
    platforms: [.macOS("14.0")],
    products: [
        .executable(name: "secondchair-screen", targets: ["secondchair-screen"]),
    ],
    targets: [
        .executableTarget(
            name: "secondchair-screen",
            path: "Sources/secondchair-screen"
        ),
    ]
)
