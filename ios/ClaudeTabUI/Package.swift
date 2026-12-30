// swift-tools-version:6.0
// ClaudeTabUI: the reference app's iOS chat (tab strip, YOU/CLAUDE transcript, status block, composer, cards) as ONE package
// that every app with a claude_tab backend uses: the apps that share it. It sits next to the engine it talks to
// (`hub/claude_tab`), and speaks only claude_tab's `/v1/chat/*` wire format.
//
//   ClaudeTabCore  pure logic: the wire models, the reducer, the status lines, the attachment plan, the HTTP calls over an
//                  injected transport. No UIKit, so `swift test` runs it on macOS.
//   ClaudeTabUI    the SwiftUI views and the observable store. Theme, product name and transport are injected.
//   AppDesign      the one design system, usable without the chat: colour roles (AppColour, AppTheme), the type
//                  scale (Font.app), corners, shading, spacing, and the shared components (top bar, logo, buttons, choice
//                  chips, segmented control, tags, banners, cards). An app adopts it with ONE values file (an `AppTheme`)
//                  and `.appTheme(...)` at its root. Pure numbers build on macOS too, so `swift test` checks them.
//   VideoPrep      the reference app's video compression before upload (AVFoundation only, so `swift test` encodes real
//                  clips on macOS).
//
// HOW AN APP REFERENCES IT: PrinterPilot in-repo (`ios/ClaudeTabUI`); another app by a relative path from its own repo. See README.md.
import PackageDescription

let package = Package(
    name: "ClaudeTabUI",
    platforms: [.iOS("26.0"), .macOS(.v15)],
    products: [
        .library(name: "ClaudeTabUI", targets: ["ClaudeTabUI"]),
        .library(name: "ClaudeTabCore", targets: ["ClaudeTabCore"]),
        .library(name: "AppDesign", targets: ["AppDesign"]),
        .library(name: "VideoPrep", targets: ["VideoPrep"]),
    ],
    targets: [
        .target(name: "ClaudeTabCore"),
        .target(name: "AppDesign"),
        // The reference app's video compression (VideoTranscoder.swift is a verbatim copy of the reference app's, Swift
        // 5 mode as it is there).
        .target(name: "VideoPrep", swiftSettings: [.swiftLanguageMode(.v5)]),
        .target(name: "ClaudeTabUI", dependencies: ["ClaudeTabCore", "AppDesign", "VideoPrep"]),
        .testTarget(name: "ClaudeTabCoreTests", dependencies: ["ClaudeTabCore"]),
        .testTarget(name: "AppDesignTests", dependencies: ["AppDesign"]),
        .testTarget(name: "VideoPrepTests", dependencies: ["VideoPrep"], swiftSettings: [.swiftLanguageMode(.v5)]),
        // iOS only (hosted SwiftUI views on a simulator): `xcodebuild test -scheme ClaudeTabUI-Package`; empty on macOS.
        .testTarget(name: "ClaudeTabUITests", dependencies: ["ClaudeTabUI"]),
    ]
)
