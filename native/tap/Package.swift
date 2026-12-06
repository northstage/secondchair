// swift-tools-version:5.9
import PackageDescription

let package = Package(
    name: "secondchair-tap",
    platforms: [.macOS("14.4")],
    products: [
        .executable(name: "secondchair-tap", targets: ["secondchair-tap"]),
    ],
    targets: [
        .executableTarget(
            name: "secondchair-tap",
            path: "Sources/secondchair-tap"
        ),
    ]
)
