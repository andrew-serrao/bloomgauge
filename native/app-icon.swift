import AppKit
import ImageIO
import UniformTypeIdentifiers

/// BloomGauge's icons, from the mark in BloomMark.swift (logo option A, "Bloom Dial").
///
///     app-icon <folder.iconset>   the app icon, every size iconutil wants, each drawn at its own
///                                 pixel size (build-app.sh turns the folder into Bloom.icns)
///     app-icon --web <folder>     the web and phone icons in public/ (run after a logo change)
@main
struct AppIcon {
    static func save(_ image: CGImage, _ url: URL) throws {
        guard let destination = CGImageDestinationCreateWithURL(url as CFURL, UTType.png.identifier as CFString, 1, nil) else {
            throw CocoaError(.fileWriteUnknown, userInfo: [NSFilePathErrorKey: url.path])
        }
        CGImageDestinationAddImage(destination, image, nil)
        guard CGImageDestinationFinalize(destination) else { throw CocoaError(.fileWriteUnknown, userInfo: [NSFilePathErrorKey: url.path]) }
    }

    /// The 16 and 32 px icons (Finder lists, Spotlight) take the bolder gauge, which stays visible there.
    static func appIcon(pixels: Int) -> CGImage {
        BloomMark.render(width: pixels, height: pixels) { BloomMark.drawAppIcon($0, gauge: pixels <= 32 ? .bold : .regular) }
    }

    static func tile(pixels: Int) -> CGImage {
        BloomMark.render(width: pixels, height: pixels) { BloomMark.drawTile($0) }
    }

    static func main() throws {
        let arguments = Array(CommandLine.arguments.dropFirst())
        if arguments.count == 2, arguments[0] == "--web" {
            let folder = URL(fileURLWithPath: arguments[1], isDirectory: true)
            try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
            // Square tiles: iOS and Android round the corners themselves.
            try save(tile(pixels: 192), folder.appendingPathComponent("bloom-icon-192.png"))
            try save(tile(pixels: 512), folder.appendingPathComponent("bloom-icon-512.png"))
            try save(tile(pixels: 180), folder.appendingPathComponent("apple-touch-icon.png"))
            try save(BloomMark.render(width: 32, height: 32) { ctx in
                ctx.addPath(CGPath(roundedRect: CGRect(x: 0, y: 0, width: 1024, height: 1024), cornerWidth: 230, cornerHeight: 230, transform: nil))
                ctx.clip(); BloomMark.drawTile(ctx, gauge: .bold)
            }, folder.appendingPathComponent("bloom-icon-32.png"))
            // Android draws a notification badge from its alpha alone: the silhouette, gauge cut out.
            try save(BloomMark.render(width: 96, height: 96) { ctx in
                ctx.translateBy(x: 512, y: 512); ctx.scaleBy(x: 1.3, y: 1.3); ctx.translateBy(x: -512, y: -511.5)
                BloomMark.drawSilhouette(ctx, colour: .white)
            }, folder.appendingPathComponent("bloom-badge-96.png"))
            return
        }
        guard arguments.count == 1 else {
            FileHandle.standardError.write("usage: app-icon <folder.iconset> | app-icon --web <folder>\n".data(using: .utf8)!)
            exit(2)
        }
        let folder = URL(fileURLWithPath: arguments[0], isDirectory: true)
        try FileManager.default.createDirectory(at: folder, withIntermediateDirectories: true)
        for size in [16, 32, 128, 256, 512] {
            try save(appIcon(pixels: size), folder.appendingPathComponent("icon_\(size)x\(size).png"))
            try save(appIcon(pixels: size * 2), folder.appendingPathComponent("icon_\(size)x\(size)@2x.png"))
        }
    }
}
