import AppKit
import ApplicationServices
import CoreGraphics

let expectedLabels: Set<String> = [
    "Add folders to this session", "Add folder", "Select Folder", "Choose", "Open",
    "Go to the folder:", "Go to Folder", "Go to folder:", "Cancel", "CoworkProbe"
]

func read(_ element: AXUIElement, _ name: String) -> (AXError, CFTypeRef?) {
    AXUIElementSetMessagingTimeout(element, 2)
    var value: CFTypeRef?
    let status = AXUIElementCopyAttributeValue(element, name as CFString, &value)
    return (status, value)
}

func string(_ element: AXUIElement, _ name: String) -> String {
    let (_, value) = read(element, name)
    return value as? String ?? ""
}

func describe(_ element: AXUIElement) -> [String: Any] {
    var pid: pid_t = 0
    let status = AXUIElementGetPid(element, &pid)
    let app = NSRunningApplication(processIdentifier: pid)
    return ["pid": Int(pid), "pidStatus": status.rawValue,
            "bundleIdentifier": app?.bundleIdentifier ?? "unknown",
            "role": string(element, "AXRole"), "subrole": string(element, "AXSubrole")]
}

func inspect(_ application: AXUIElement, _ attribute: String) -> [String: Any] {
    let started = Date()
    let (status, value) = read(application, attribute)
    FileHandle.standardError.write(Data("\(attribute) status=\(status.rawValue) seconds=\(Date().timeIntervalSince(started))\n".utf8))
    var result: [String: Any] = ["attribute": attribute, "status": status.rawValue,
                               "elapsedSeconds": Date().timeIntervalSince(started)]
    guard status == .success, let roots = value as? [AXUIElement] else { return result }
    result["rootCount"] = roots.count
    var observed: [[String: Any]] = []
    var visited = 0
    let deadline = Date().addingTimeInterval(10)
    func walk(_ element: AXUIElement, _ depth: Int) {
        guard depth < 8, visited < 120, Date() < deadline else { return }
        visited += 1
        let role = string(element, "AXRole")
        let labels = ["AXTitle", "AXDescription", "AXValue"].map { string(element, $0) }
        let expected = labels.filter { expectedLabels.contains($0) }
        if !expected.isEmpty || ["AXWindow", "AXSheet", "AXDialog"].contains(role) {
            var row = describe(element)
            row["expectedLabels"] = expected
            row["enabled"] = read(element, "AXEnabled").1 as? Bool ?? false
            observed.append(row)
        }
        let (childrenStatus, children) = read(element, "AXChildren")
        if childrenStatus == .success, let children = children as? [AXUIElement] {
            for child in children { walk(child, depth + 1) }
        }
    }
    for root in roots where string(root, "AXRole") != "AXMenuBar" { walk(root, 0) }
    result["visited"] = visited
    result["expectedControlsAndContainers"] = observed
    result["walkBoundReached"] = visited >= 120 || Date() >= deadline
    return result
}

var report: [String: Any] = ["accessibilityTrusted": AXIsProcessTrusted(),
                            "screenCapturePreflight": CGPreflightScreenCaptureAccess(),
                            "at": ISO8601DateFormatter().string(from: Date())]
var displayCount: UInt32 = 0
report["displayStatus"] = CGGetActiveDisplayList(0, nil, &displayCount).rawValue
report["activeDisplayCount"] = displayCount
let session = CGSessionCopyCurrentDictionary() as? [String: Any] ?? [:]
for key in ["kCGSSessionOnConsoleKey", "kCGSessionLoginDoneKey", "CGSSessionScreenIsLocked"] {
    if let value = session[key] as? Bool { report[key] = value }
}
let scopedBundles = ["com.apple.Terminal", "com.apple.dock", "com.apple.loginwindow", "com.anthropic.claudefordesktop"]
report["scopedApplications"] = NSWorkspace.shared.runningApplications.compactMap { app -> [String: Any]? in
    guard let bundle = app.bundleIdentifier, scopedBundles.contains(bundle) else { return nil }
    return ["pid": Int(app.processIdentifier), "bundleIdentifier": bundle,
            "active": app.isActive, "hidden": app.isHidden, "finishedLaunching": app.isFinishedLaunching]
}
if CommandLine.arguments.contains("--preflight") {
    let data = try JSONSerialization.data(withJSONObject: report, options: [.prettyPrinted, .sortedKeys])
    FileHandle.standardOutput.write(data)
    exit(0)
}
if let app = NSWorkspace.shared.runningApplications.first(where: {
    $0.bundleURL?.path == "/Applications/Claude.app"
}), AXIsProcessTrusted() {
    let application = AXUIElementCreateApplication(app.processIdentifier)
    AXUIElementSetMessagingTimeout(application, 2)
    report["claudePID"] = Int(app.processIdentifier)
    let system = AXUIElementCreateSystemWide()
    AXUIElementSetMessagingTimeout(system, 2)
    let (focusStatus, focused) = read(system, "AXFocusedApplication")
    report["focusedApplicationStatus"] = focusStatus.rawValue
    if let focused, CFGetTypeID(focused) == AXUIElementGetTypeID() {
        report["focusedApplication"] = describe(focused as! AXUIElement)
    }
    let (elementStatus, focusedElement) = read(system, "AXFocusedUIElement")
    report["focusedElementStatus"] = elementStatus.rawValue
    if let focusedElement, CFGetTypeID(focusedElement) == AXUIElementGetTypeID() {
        report["focusedElement"] = describe(focusedElement as! AXUIElement)
    }
    let windows = CGWindowListCopyWindowInfo([.optionOnScreenOnly, .excludeDesktopElements], kCGNullWindowID) as? [[String: Any]] ?? []
    report["scopedWindows"] = windows.compactMap { row -> [String: Any]? in
        guard let pid = row[kCGWindowOwnerPID as String] as? Int else { return nil }
        let owner = NSRunningApplication(processIdentifier: pid_t(pid))
        let bundle = owner?.bundleIdentifier ?? "unknown"
        let ownerName = row[kCGWindowOwnerName as String] as? String ?? "unknown"
        let panelService = bundle.lowercased().contains("openandsavepanel") || ownerName.lowercased().replacingOccurrences(of: " ", with: "").contains("openandsavepanel")
        guard pid == Int(app.processIdentifier) || panelService else { return nil }
        return ["pid": pid, "bundleIdentifier": bundle, "ownerName": ownerName,
                "layer": row[kCGWindowLayer as String] ?? -1,
                "onscreen": row[kCGWindowIsOnscreen as String] ?? false]
    }
    report["AXWindows"] = inspect(application, "AXWindows")
    report["AXChildren"] = inspect(application, "AXChildren")
} else {
    report["error"] = "Claude process missing or observer Accessibility unavailable"
}
let data = try JSONSerialization.data(withJSONObject: report, options: [.prettyPrinted, .sortedKeys])
FileHandle.standardOutput.write(data)
