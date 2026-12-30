// Enlarge the GitHub Actions desktop for the wallet tour, using a supported mode.
import CoreGraphics
import Foundation

let display = CGMainDisplayID()
let bounds = CGDisplayBounds(display)
print("macOS display before wallet tour: \(Int(bounds.width))x\(Int(bounds.height))")

if bounds.width < 1600 || bounds.height < 1000 {
    let modes = (CGDisplayCopyAllDisplayModes(display, nil) as? [CGDisplayMode] ?? [])
        .filter { $0.isUsableForDesktopGUI() && $0.width >= 1440 && $0.height >= 900 }
    let preferred = modes.filter { $0.width >= 1600 && $0.height >= 1000 }
    let candidates = preferred.isEmpty ? modes : preferred
    if let mode = candidates.min(by: { $0.width * $0.height < $1.width * $1.height }) {
        var configuration: CGDisplayConfigRef?
        let begin = CGBeginDisplayConfiguration(&configuration)
        if begin == .success, let configuration = configuration {
            let result = CGConfigureDisplayWithDisplayMode(configuration, display, mode, nil)
            if result == .success {
                let completed = CGCompleteDisplayConfiguration(configuration, .forSession)
                print("Requested display \(mode.width)x\(mode.height): \(completed.rawValue)")
            } else {
                CGCancelDisplayConfiguration(configuration)
                print("Could not configure display: \(result.rawValue)")
            }
        } else {
            print("Could not begin display configuration: \(begin.rawValue)")
        }
    } else {
        print("No larger supported display mode; using the current desktop")
    }
}
let finalBounds = CGDisplayBounds(display)
print("macOS display for wallet tour: \(Int(finalBounds.width))x\(Int(finalBounds.height))")
