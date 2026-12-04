import AppKit

/// BloomGauge's mark, "Bloom Dial" (logo option A, chosen by Andrew on Oct 1 2026): a solid
/// five-petal lime flower whose face is a dark gauge with a needle. The geometry and colours are
/// work/brand-2026-10-01/bloomgauge-logos.swift (drawA); public/bloom-icon.svg and
/// components/dashboard/bloom-mark.tsx draw the same shapes for the web.
///
/// Drawn on a 1024-unit canvas, y down, angles clockwise from 12 o'clock. Used by the app icon
/// (app-icon.swift, at build time) and by the menu bar icon (App.swift, at run time).
enum BloomMark {
    static let forest = CGColor(srgbRed: 0x17 / 255.0, green: 0x3b / 255.0, blue: 0x2e / 255.0, alpha: 1)  // #173b2e
    static let lime = CGColor(srgbRed: 0xd9 / 255.0, green: 0xee / 255.0, blue: 0x8c / 255.0, alpha: 1)    // #d9ee8c

    /// The gauge cut into the flower. `regular` is option A as drawn. `bold` thickens it for
    /// renderings of a few pixels (the 16 and 32 px app icons), where the regular track would
    /// be under a pixel wide and vanish.
    struct Gauge {
        var track: CGFloat, needleBase: CGFloat, needleTip: CGFloat, hub: CGFloat, pivot: CGFloat
        static let regular = Gauge(track: 62, needleBase: 46, needleTip: 18, hub: 62, pivot: 21)
        static let bold = Gauge(track: 92, needleBase: 64, needleTip: 28, hub: 86, pivot: 28)
    }

    static let scale: CGFloat = 0.94
    /// The optical centre of the five-lobed shape (its bounding box is centred on the canvas).
    static let centre = CGPoint(x: 512, y: 512 + 21 * scale)

    static func point(_ c: CGPoint, _ r: CGFloat, _ degrees: CGFloat) -> CGPoint {
        let a = degrees * .pi / 180
        return CGPoint(x: c.x + r * sin(a), y: c.y - r * cos(a))
    }
    static func disc(_ c: CGPoint, _ r: CGFloat) -> CGPath {
        CGPath(ellipseIn: CGRect(x: c.x - r, y: c.y - r, width: 2 * r, height: 2 * r), transform: nil)
    }
    /// Convex hull of two circles: the tapered needle.
    static func capsule(_ p1: CGPoint, _ r1: CGFloat, _ p2: CGPoint, _ r2: CGFloat, steps: Int = 160) -> CGPath {
        let dx = p2.x - p1.x, dy = p2.y - p1.y
        let d = max(hypot(dx, dy), 0.0001)
        let ux = dx / d, uy = dy / d, vx = -uy, vy = ux
        let phi = asin(max(-1, min(1, (r2 - r1) / d)))
        func map(_ x: CGFloat, _ y: CGFloat) -> CGPoint { CGPoint(x: p1.x + x * vx + y * ux, y: p1.y + x * vy + y * uy) }
        var points: [CGPoint] = []
        for i in 0...steps { let t = -phi + (.pi + 2 * phi) * CGFloat(i) / CGFloat(steps); points.append(map(r2 * cos(t), d + r2 * sin(t))) }
        for i in 0...steps { let t = .pi + phi + (.pi - 2 * phi) * CGFloat(i) / CGFloat(steps); points.append(map(r1 * cos(t), r1 * sin(t))) }
        let path = CGMutablePath(); path.addLines(between: points); path.closeSubpath(); return path
    }

    /// The flower: five lobes around a centre disc.
    static var blossom: CGPath {
        let path = CGMutablePath(), c = centre, s = scale
        for i in 0..<5 { path.addPath(disc(point(c, 226 * s, CGFloat(i) * 72), 176 * s)) }
        path.addPath(disc(c, 214 * s))
        return path
    }
    /// The dial's track: a thick arc open at the bottom, with round caps.
    static func track(_ gauge: Gauge) -> CGPath {
        let c = centre, s = scale, n = 360
        let line = CGMutablePath()
        line.addLines(between: (0...n).map { point(c, 212 * s, -135 + 270 * CGFloat($0) / CGFloat(n)) })
        return line.copy(strokingWithWidth: gauge.track * s, lineCap: .round, lineJoin: .round, miterLimit: 10)
    }
    /// The needle at about two thirds, and the hub it turns on (filled one at a time: their
    /// windings differ, so one combined path would leave a hole where they overlap).
    static func needle(_ gauge: Gauge) -> CGPath {
        let c = centre, s = scale
        return capsule(c, gauge.needleBase * s, point(c, (172 - gauge.needleTip) * s, 60), gauge.needleTip * s)
    }
    static func hub(_ gauge: Gauge) -> CGPath { disc(centre, gauge.hub * scale) }
    static func pivot(_ gauge: Gauge) -> CGPath { disc(centre, gauge.pivot * scale) }

    /// The flower and its gauge on a forest background already in place (canvas units).
    static func drawMark(_ ctx: CGContext, gauge: Gauge = .regular) {
        ctx.setFillColor(lime); ctx.addPath(blossom); ctx.fillPath()
        ctx.setFillColor(forest)
        for part in [track(gauge), needle(gauge), hub(gauge)] { ctx.addPath(part); ctx.fillPath() }
        ctx.setFillColor(lime); ctx.addPath(pivot(gauge)); ctx.fillPath()
    }
    /// One colour with the gauge cut out (transparent): the menu bar template and push badge.
    static func drawSilhouette(_ ctx: CGContext, colour: CGColor, gauge: Gauge = .regular) {
        ctx.saveGState()
        ctx.setFillColor(colour); ctx.addPath(blossom); ctx.fillPath()
        ctx.setBlendMode(.destinationOut)
        for part in [track(gauge), needle(gauge), hub(gauge)] { ctx.addPath(part); ctx.fillPath() }
        ctx.setBlendMode(.normal)
        ctx.addPath(pivot(gauge)); ctx.fillPath()
        ctx.restoreGState()
    }

    /// The square tile (option A as drawn): forest to the edges. Web, phone and push icons;
    /// iOS and Android round the corners themselves.
    static func drawTile(_ ctx: CGContext, gauge: Gauge = .regular) {
        ctx.setFillColor(forest); ctx.fill(CGRect(x: 0, y: 0, width: 1024, height: 1024))
        drawMark(ctx, gauge: gauge)
    }

    /// macOS app icon grid: an 824-unit plate with continuous (squircle) corners inside the
    /// 1024 canvas, the standard 100-unit margin, so it sits with other apps in the Dock.
    static let plate = CGRect(x: 100, y: 100, width: 824, height: 824)
    static let plateRadius: CGFloat = 185.4
    static func continuousRect(_ r: CGRect, radius: CGFloat) -> CGPath {
        // Apple's continuous corner, as the widely used cubic approximation of UIBezierPath's.
        let p = CGMutablePath(), k = radius
        let (x0, y0, x1, y1) = (r.minX, r.minY, r.maxX, r.maxY)
        p.move(to: CGPoint(x: x0 + 1.528665 * k, y: y0))
        p.addLine(to: CGPoint(x: x1 - 1.528665 * k, y: y0))
        p.addCurve(to: CGPoint(x: x1 - 0.631494 * k, y: y0 + 0.074911 * k), control1: CGPoint(x: x1 - 1.088493 * k, y: y0), control2: CGPoint(x: x1 - 0.868407 * k, y: y0))
        p.addCurve(to: CGPoint(x: x1 - 0.074911 * k, y: y0 + 0.631494 * k), control1: CGPoint(x: x1 - 0.372824 * k, y: y0 + 0.169060 * k), control2: CGPoint(x: x1 - 0.169060 * k, y: y0 + 0.372824 * k))
        p.addCurve(to: CGPoint(x: x1, y: y0 + 1.528665 * k), control1: CGPoint(x: x1, y: y0 + 0.868407 * k), control2: CGPoint(x: x1, y: y0 + 1.088493 * k))
        p.addLine(to: CGPoint(x: x1, y: y1 - 1.528665 * k))
        p.addCurve(to: CGPoint(x: x1 - 0.074911 * k, y: y1 - 0.631494 * k), control1: CGPoint(x: x1, y: y1 - 1.088493 * k), control2: CGPoint(x: x1, y: y1 - 0.868407 * k))
        p.addCurve(to: CGPoint(x: x1 - 0.631494 * k, y: y1 - 0.074911 * k), control1: CGPoint(x: x1 - 0.169060 * k, y: y1 - 0.372824 * k), control2: CGPoint(x: x1 - 0.372824 * k, y: y1 - 0.169060 * k))
        p.addCurve(to: CGPoint(x: x1 - 1.528665 * k, y: y1), control1: CGPoint(x: x1 - 0.868407 * k, y: y1), control2: CGPoint(x: x1 - 1.088493 * k, y: y1))
        p.addLine(to: CGPoint(x: x0 + 1.528665 * k, y: y1))
        p.addCurve(to: CGPoint(x: x0 + 0.631494 * k, y: y1 - 0.074911 * k), control1: CGPoint(x: x0 + 1.088493 * k, y: y1), control2: CGPoint(x: x0 + 0.868407 * k, y: y1))
        p.addCurve(to: CGPoint(x: x0 + 0.074911 * k, y: y1 - 0.631494 * k), control1: CGPoint(x: x0 + 0.372824 * k, y: y1 - 0.169060 * k), control2: CGPoint(x: x0 + 0.169060 * k, y: y1 - 0.372824 * k))
        p.addCurve(to: CGPoint(x: x0, y: y1 - 1.528665 * k), control1: CGPoint(x: x0, y: y1 - 0.868407 * k), control2: CGPoint(x: x0, y: y1 - 1.088493 * k))
        p.addLine(to: CGPoint(x: x0, y: y0 + 1.528665 * k))
        p.addCurve(to: CGPoint(x: x0 + 0.074911 * k, y: y0 + 0.631494 * k), control1: CGPoint(x: x0, y: y0 + 1.088493 * k), control2: CGPoint(x: x0, y: y0 + 0.868407 * k))
        p.addCurve(to: CGPoint(x: x0 + 0.631494 * k, y: y0 + 0.074911 * k), control1: CGPoint(x: x0 + 0.169060 * k, y: y0 + 0.372824 * k), control2: CGPoint(x: x0 + 0.372824 * k, y: y0 + 0.169060 * k))
        p.addCurve(to: CGPoint(x: x0 + 1.528665 * k, y: y0), control1: CGPoint(x: x0 + 0.868407 * k, y: y0), control2: CGPoint(x: x0 + 1.088493 * k, y: y0))
        p.closeSubpath()
        return p
    }
    /// The app icon: the forest plate, and option A's tile scaled into it.
    static func drawAppIcon(_ ctx: CGContext, gauge: Gauge = .regular) {
        ctx.saveGState()
        ctx.addPath(continuousRect(plate, radius: plateRadius)); ctx.clip()
        ctx.setFillColor(forest); ctx.fill(plate)
        ctx.translateBy(x: plate.minX, y: plate.minY); ctx.scaleBy(x: plate.width / 1024, y: plate.height / 1024)
        drawMark(ctx, gauge: gauge)
        ctx.restoreGState()
    }

    /// A transparent sRGB bitmap of `width` x `height` pixels, drawn in canvas units (y down).
    static func render(width: Int, height: Int, units: CGSize = CGSize(width: 1024, height: 1024), _ draw: (CGContext) -> Void) -> CGImage {
        let ctx = CGContext(data: nil, width: width, height: height, bitsPerComponent: 8, bytesPerRow: 0,
                            space: CGColorSpace(name: CGColorSpace.sRGB)!, bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)!
        ctx.setAllowsAntialiasing(true); ctx.setShouldAntialias(true); ctx.interpolationQuality = .high
        ctx.translateBy(x: 0, y: CGFloat(height)); ctx.scaleBy(x: CGFloat(width) / units.width, y: -CGFloat(height) / units.height)
        draw(ctx)
        return ctx.makeImage()!
    }
}

/// The menu bar glance's mark on the icon (menubar_glance.py names it; App.swift's BloomGlance
/// carries it). Shapes on the template image, no colour: `alert` is a "!" beside the flower
/// (no paid job for Guardian's 15 quiet minutes while the work is out there: demand held or
/// Macs like this one busy), `problem` a solid badge with the "!" cut out (not earning for a
/// known reason), `paused` the flower dimmed (Darkbloom stopped on purpose).
enum BloomMenuBarBadge: String { case plain, alert, problem, paused }

/// The menu bar icon: the mark's silhouette as a template image, so macOS tints it for light
/// and dark menu bars. Vector-drawn at each screen scale, so it stays crisp at 1x and 2x. At
/// 16 points the flower stands 15 points tall, the size of the leaf symbol it replaces. The
/// glance's badge stays inside the same 16 points, so the menu bar never shifts.
func bloomMenuBarImage(points: CGFloat = 16, badge: BloomMenuBarBadge = .plain, description: String = "BloomGauge") -> NSImage {
    let image = NSImage(size: NSSize(width: points, height: points), flipped: true) { rect in
        guard let ctx = NSGraphicsContext.current?.cgContext else { return false }
        // One layer, so the cut-outs below clear only the icon's own pixels and a paused
        // icon dims as a whole (the dial stays cut out).
        ctx.saveGState()
        if badge == .paused { ctx.setAlpha(0.45) }
        ctx.beginTransparencyLayer(auxiliaryInfo: nil)
        ctx.saveGState()
        // The flower's bounding box is 735 x 715 canvas units around (512, 511.5): centre it,
        // 715/760 of the image tall.
        let k = rect.height / 760
        ctx.translateBy(x: rect.midX - 512 * k, y: rect.midY - 511.5 * k)
        ctx.scaleBy(x: k, y: k)
        BloomMark.drawSilhouette(ctx, colour: .black, gauge: bloomMenuBarGauge)
        ctx.restoreGState()
        if badge == .alert || badge == .problem { bloomDrawMenuBarBadge(ctx, badge, in: rect) }
        ctx.endTransparencyLayer()
        ctx.restoreGState()
        return true
    }
    image.isTemplate = true
    image.accessibilityDescription = description
    return image
}
/// A little bolder than the regular gauge, so the track stays about 1.5 px wide at 16 points on a 1x screen.
let bloomMenuBarGauge = BloomMark.Gauge(track: 78, needleBase: 56, needleTip: 24, hub: 74, pivot: 25)

/// The badge in the icon's lower right (points of a 16-point icon, y down), where the dial is
/// open and the needle never points. `alert`: a bold "!" with a clear halo cut from the flower.
/// `problem`: a solid disc with the "!" cut out, ringed by a clear gap.
func bloomDrawMenuBarBadge(_ ctx: CGContext, _ badge: BloomMenuBarBadge, in rect: CGRect) {
    let s = rect.width / 16
    func at(_ x: CGFloat, _ y: CGFloat) -> CGPoint { CGPoint(x: rect.minX + x * s, y: rect.minY + y * s) }
    /// An exclamation mark: a bar with round ends from `top` to `bottom`, over a dot.
    func bang(x: CGFloat, top: CGFloat, bottom: CGFloat, width: CGFloat, dot: CGFloat, radius: CGFloat) -> CGPath {
        let bar = CGMutablePath()
        bar.move(to: at(x, top)); bar.addLine(to: at(x, bottom))
        let path = CGMutablePath()
        path.addPath(bar.copy(strokingWithWidth: width * s, lineCap: .round, lineJoin: .round, miterLimit: 10))
        path.addPath(BloomMark.disc(at(x, dot), radius * s))
        return path
    }
    ctx.saveGState()
    ctx.setFillColor(.black)
    if badge == .problem {
        let c = at(12.2, 12.2)
        ctx.setBlendMode(.destinationOut)
        ctx.addPath(BloomMark.disc(c, 4.5 * s)); ctx.fillPath()
        ctx.setBlendMode(.normal)
        ctx.addPath(BloomMark.disc(c, 3.6 * s)); ctx.fillPath()
        ctx.setBlendMode(.destinationOut)
        ctx.addPath(bang(x: 12.2, top: 10.1, bottom: 12.25, width: 1.3, dot: 14.3, radius: 0.68)); ctx.fillPath()
    } else {
        let mark = bang(x: 13.6, top: 9.0, bottom: 12.6, width: 1.8, dot: 14.9, radius: 1.0)
        ctx.setBlendMode(.destinationOut)
        ctx.addPath(mark.copy(strokingWithWidth: 1.8 * s, lineCap: .round, lineJoin: .round, miterLimit: 10))
        ctx.addPath(mark); ctx.fillPath()
        ctx.setBlendMode(.normal)
        ctx.addPath(mark); ctx.fillPath()
    }
    ctx.restoreGState()
}
