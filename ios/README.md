# InvestingTool (iOS)

Read-only SwiftUI client for the local API in `../api`.

- Prerequisites: Xcode and XcodeGen (`brew install xcodegen`).
- Start the API first, from the repo root: `python3 -m api.server` (serves http://127.0.0.1:8765).
- Generate the project: `cd ios && xcodegen generate`. `project.yml` is the source of truth;
  `InvestingTool.xcodeproj` is generated and git-ignored.
- Run tests:
  `xcodebuild test -project InvestingTool.xcodeproj -scheme InvestingTool -destination 'platform=iOS Simulator,name=iPhone 18 Pro' -derivedDataPath /tmp/InvestingTool-dd`
  Keep derived data outside `~/Documents`: CodeSign rejects the `com.apple.provenance` xattrs there.
- Run the app: open the generated project in Xcode and press Run, or install the built `.app`
  on a booted simulator with `xcrun simctl install booted <path-to-InvestingTool.app>`.
