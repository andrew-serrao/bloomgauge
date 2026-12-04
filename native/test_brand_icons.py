"""BloomGauge's icons are the Bloom Dial mark (logo option A, Andrew Oct 1 2026).

native/BloomMark.swift draws it: app-icon.swift turns it into the app icon (every iconset size)
and the web icons in public/, and App.swift into the menu bar's template icon. The web pages
link the icons, and the in-app header and setup screen show the same mark.
"""

from swift_harness import compile_swift
from pathlib import Path
import json, re, shutil, struct, subprocess, tempfile, unittest, zlib

NATIVE = Path(__file__).resolve().parent
ROOT = NATIVE.parent
FOREST, LIME = (0x17, 0x3B, 0x2E), (0xD9, 0xEE, 0x8C)


def read_png(path):
    """(width, height, rows of RGBA tuples) for an 8-bit RGB or RGBA, non-interlaced PNG."""
    data = Path(path).read_bytes()
    assert data[:8] == b'\x89PNG\r\n\x1a\n', path
    pos, idat, header = 8, b'', None
    while pos < len(data):
        (length,), kind = struct.unpack('>I', data[pos : pos + 4]), data[pos + 4 : pos + 8]
        body = data[pos + 8 : pos + 8 + length]
        if kind == b'IHDR':
            header = struct.unpack('>IIBBBBB', body)
        elif kind == b'IDAT':
            idat += body
        pos += 12 + length
    width, height, depth, colour, _, _, interlace = header
    assert depth == 8 and colour in (2, 6) and not interlace, (path, header)
    bpp = 4 if colour == 6 else 3
    raw, stride, rows, previous = zlib.decompress(idat), width * bpp, [], bytearray(width * bpp)
    for y in range(height):
        kind, line = raw[y * (stride + 1)], bytearray(raw[y * (stride + 1) + 1 : (y + 1) * (stride + 1)])
        for i in range(stride):
            a = line[i - bpp] if i >= bpp else 0
            b, c = previous[i], previous[i - bpp] if i >= bpp else 0
            if kind == 1:
                line[i] = (line[i] + a) & 0xFF
            elif kind == 2:
                line[i] = (line[i] + b) & 0xFF
            elif kind == 3:
                line[i] = (line[i] + (a + b) // 2) & 0xFF
            elif kind == 4:
                p = a + b - c
                pa, pb, pc = abs(p - a), abs(p - b), abs(p - c)
                line[i] = (line[i] + (a if pa <= pb and pa <= pc else b if pb <= pc else c)) & 0xFF
        rows.append([tuple(line[x * bpp : x * bpp + bpp]) + (() if bpp == 4 else (255,)) for x in range(width)])
        previous = line
    return width, height, rows


def near(pixel, rgb, alpha=255, tolerance=6):
    return abs(pixel[3] - alpha) <= tolerance and (
        alpha == 0 or all(abs(p - q) <= tolerance for p, q in zip(pixel, rgb))
    )


def icon_tool():
    """app-icon.swift with the mark, as one main.swift (which can't use @main)."""
    tool = (NATIVE / 'app-icon.swift').read_text().replace('@main\nstruct AppIcon', 'struct AppIcon')
    return compile_swift(tool + '\n' + (NATIVE / 'BloomMark.swift').read_text() + '\ntry AppIcon.main()\n')


@unittest.skipUnless(shutil.which('swiftc'), 'Swift compiler required')
class BrandIconTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        cls.out = Path(cls.tmp.name)
        tool = icon_tool()
        for args in ([cls.out / 'Bloom.iconset'], ['--web', cls.out / 'web']):
            result = subprocess.run([str(tool), *map(str, args)], capture_output=True, text=True, timeout=60)
            assert result.returncode == 0, result.stderr

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def test_the_app_icon_has_every_size_on_the_macos_plate(self):
        iconset = self.out / 'Bloom.iconset'
        for size in (16, 32, 128, 256, 512):
            for name, pixels in ((f'icon_{size}x{size}.png', size), (f'icon_{size}x{size}@2x.png', size * 2)):
                width, height, _ = read_png(iconset / name)
                self.assertEqual((width, height), (pixels, pixels), name)
        _, _, px = read_png(iconset / 'icon_512x512@2x.png')
        # Transparent outside the 824-unit plate (the standard 100-unit margin), forest inside it.
        for x, y in ((40, 40), (512, 50), (980, 980), (110, 110)):
            self.assertTrue(near(px[y][x], None, alpha=0), (x, y, px[y][x]))
        for x, y in ((120, 512), (512, 120), (904, 512), (512, 904)):
            self.assertTrue(near(px[y][x], FOREST), (x, y, px[y][x]))
        # Option A scaled into the plate (824/1024): lime petals, the forest dial, the lime pivot.
        k, cy = 824 / 1024, 100 + 531.74 * 824 / 1024
        self.assertTrue(near(px[round(100 + 230 * k)][512], LIME), 'top petal')
        self.assertTrue(near(px[round(cy - 199.28 * k)][512], FOREST), 'dial track')
        self.assertTrue(near(px[round(cy + 35 * k)][512], FOREST), 'hub')
        self.assertTrue(near(px[round(cy)][512], LIME), 'pivot')
        if shutil.which('iconutil'):
            icns = self.out / 'Bloom.icns'
            result = subprocess.run(['iconutil', '-c', 'icns', str(iconset), '-o', str(icns)], capture_output=True, text=True)
            self.assertEqual(result.returncode, 0, result.stderr)
            self.assertGreater(icns.stat().st_size, 20000)

    def test_public_icons_are_the_generated_ones(self):
        """public/ holds app-icon --web's output; regenerate it after a logo change."""
        for name, size in (
            ('bloom-icon-192.png', 192),
            ('bloom-icon-512.png', 512),
            ('apple-touch-icon.png', 180),
            ('bloom-icon-32.png', 32),
            ('bloom-badge-96.png', 96),
        ):
            committed, fresh = read_png(ROOT / 'public' / name), read_png(self.out / 'web' / name)
            self.assertEqual(committed[:2], (size, size), name)
            self.assertEqual(fresh[:2], (size, size), name)
            # Edge pixels may shift a little between macOS versions; another logo would not.
            off = sum(
                max(abs(a - b) for a, b in zip(p, q)) > 48
                for row, other in zip(committed[2], fresh[2])
                for p, q in zip(row, other)
            )
            self.assertLess(off, size * size * 0.01, name)
        # Phone and push icons are square tiles (iOS and Android round them): forest to the corners.
        _, _, tile = read_png(ROOT / 'public' / 'bloom-icon-192.png')
        self.assertTrue(near(tile[1][1], FOREST) and near(tile[190][190], FOREST))
        self.assertTrue(near(tile[100][96], LIME), 'pivot')
        # Android's badge uses only the alpha: the silhouette, the dial cut out.
        _, _, badge = read_png(ROOT / 'public' / 'bloom-badge-96.png')
        self.assertTrue(near(badge[2][2], None, alpha=0))
        self.assertEqual(badge[14][48][3], 255, 'top petal')
        self.assertTrue(near(badge[50][48], (255, 255, 255)), 'pivot')
        self.assertLess(badge[26][48][3], 40, 'dial track')

    def test_the_menu_bar_icon_is_a_template_of_the_mark(self):
        harness = """
let image = bloomMenuBarImage()
precondition(image.isTemplate && image.size == NSSize(width: 16, height: 16))
precondition(image.accessibilityDescription == "BloomGauge")
for scale in [1, 2] {
    let n = 16 * scale
    var px = [UInt8](repeating: 0, count: n * n * 4)
    let ctx = CGContext(data: &px, width: n, height: n, bitsPerComponent: 8, bytesPerRow: n * 4,
                        space: CGColorSpace(name: CGColorSpace.sRGB)!, bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)!
    ctx.scaleBy(x: CGFloat(scale), y: CGFloat(scale))
    NSGraphicsContext.current = NSGraphicsContext(cgContext: ctx, flipped: false)
    image.draw(in: NSRect(x: 0, y: 0, width: 16, height: 16))
    // Row 0 of the buffer is the top. Alpha at (x, y) points from the top left.
    func alpha(_ x: Double, _ y: Double) -> UInt8 { px[(Int(y * Double(scale)) * n + Int(x * Double(scale))) * 4 + 3] }
    precondition(alpha(0.5, 0.5) == 0, "corner")
    precondition(alpha(8, 1.6) > 200, "top petal")
    let cut = (0..<6).map { alpha(8, 3.0 + Double($0) * 0.25) }.min()!
    precondition(cut < 90, "the dial is cut out: \\(cut)")
    // The pivot is a dot about a point wide: solid enough to see at 2x.
    if scale == 2 { precondition(max(alpha(7.9, 8.42), alpha(8.1, 8.42)) > 120, "pivot") }
}
print("Menu bar icon passed")
"""
        exe = compile_swift((NATIVE / 'BloomMark.swift').read_text() + '\n' + harness)
        result = subprocess.run([str(exe)], capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('Menu bar icon passed', result.stdout)

    def test_the_menu_bar_glance_marks_are_shapes_on_the_template(self):
        """The glance's badges (menubar_glance.py, App.swift): still one template image, the same
        16 points; the idle "!" and the problem badge are shapes cut clear of the flower, and a
        paused icon dims as a whole with its dial still cut out."""
        harness = """
func pixels(_ badge: BloomMenuBarBadge, _ scale: Int) -> (Double, Double) -> UInt8 {
    let image = bloomMenuBarImage(badge: badge, description: "BloomGauge: test")
    precondition(image.isTemplate && image.size == NSSize(width: 16, height: 16))
    precondition(image.accessibilityDescription == "BloomGauge: test")
    let n = 16 * scale
    var px = [UInt8](repeating: 0, count: n * n * 4)
    let ctx = CGContext(data: &px, width: n, height: n, bitsPerComponent: 8, bytesPerRow: n * 4,
                        space: CGColorSpace(name: CGColorSpace.sRGB)!, bitmapInfo: CGImageAlphaInfo.premultipliedLast.rawValue)!
    ctx.scaleBy(x: CGFloat(scale), y: CGFloat(scale))
    NSGraphicsContext.current = NSGraphicsContext(cgContext: ctx, flipped: false)
    image.draw(in: NSRect(x: 0, y: 0, width: 16, height: 16))
    let copy = px
    return { x, y in copy[(Int(y * Double(scale)) * n + Int(x * Double(scale))) * 4 + 3] }
}
precondition(BloomMenuBarBadge(rawValue: "plain") == .plain && BloomMenuBarBadge(rawValue: "nope") == nil)
for scale in [1, 2] {
    let plain = pixels(.plain, scale), alert = pixels(.alert, scale), problem = pixels(.problem, scale)
    let paused = pixels(.paused, scale)
    // Away from the badge, every mark is the plain flower.
    for (x, y) in [(8.0, 1.6), (3.0, 6.0), (5.0, 12.5)] {
        precondition(alert(x, y) == plain(x, y) && problem(x, y) == plain(x, y), "flower at \\(x),\\(y)")
    }
    if scale == 2 {
        // alert: a "!" (bar over a dot, apart) in a clear halo where the flower was solid.
        precondition(alert(13.6, 10.5) > 200 && alert(13.6, 15.0) > 200, "the ! is drawn")
        precondition(alert(13.6, 13.6) < 60, "bar and dot are apart")
        precondition(plain(12.1, 12.5) > 200 && alert(12.1, 12.5) < 60, "halo")
        // problem: a solid disc with the "!" cut out, a clear ring between it and the flower.
        precondition(problem(10.0, 12.0) > 200 && problem(14.5, 12.0) > 200, "disc")
        precondition(problem(12.2, 11.0) < 60, "the ! is cut out")
        precondition(plain(8.1, 12.2) > 200 && problem(8.1, 12.2) < 60, "ring")
    }
    // paused: dimmed as a whole, the dial still cut out.
    precondition((90...140).contains(Int(paused(8, 1.6))), "dimmed: \\(paused(8, 1.6))")
    precondition((0..<6).map { paused(8, 3.0 + Double($0) * 0.25) }.min()! < 50, "dial")
}
print("Menu bar glance marks passed")
"""
        exe = compile_swift((NATIVE / 'BloomMark.swift').read_text() + '\n' + harness)
        result = subprocess.run([str(exe)], capture_output=True, text=True, timeout=30)
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn('Menu bar glance marks passed', result.stdout)


class BrandWiringTests(unittest.TestCase):
    def test_the_build_draws_the_icon_and_bundles_the_mark(self):
        build = (NATIVE / 'build-app.sh').read_text()
        app = re.search(r'^/usr/bin/swiftc .*"\$project_dir/native/App\.swift".*$', build, re.M).group(0)
        self.assertIn('"$project_dir/native/BloomMark.swift"', app)
        self.assertIn(
            '"$project_dir/native/app-icon.swift" "$project_dir/native/BloomMark.swift" -o "$project_dir/.build/app-icon"',
            build,
        )
        self.assertIn('"$project_dir/.build/app-icon" "$project_dir/.build/Bloom.iconset"', build)
        self.assertIn('iconutil -c icns "$project_dir/.build/Bloom.iconset" -o "$resources/Bloom.icns"', build)
        self.assertNotIn('sips', build)
        self.assertIn('statusItem?.button?.image=bloomMenuBarImage()', (NATIVE / 'App.swift').read_text())

    def test_web_pages_link_icons_that_exist(self):
        public = ROOT / 'public'
        html = (ROOT / 'index.html').read_text()
        links = re.findall(r'<link rel="(?:icon|apple-touch-icon)" href="/([^"]+)"', html)
        self.assertIn('apple-touch-icon.png', links)
        self.assertIn('bloom-icon.svg', links)
        manifest = json.loads((public / 'manifest.webmanifest').read_text())
        srcs = [icon['src'].lstrip('/') for icon in manifest['icons']]
        self.assertIn('maskable', {icon['purpose'] for icon in manifest['icons']})
        worker = (public / 'push-sw.js').read_text()
        pushed = re.findall(r"(?:icon|badge): '/([^']+)'", worker)
        self.assertEqual(len(pushed), 2)
        for name in links + srcs + pushed:
            self.assertTrue((public / name).is_file(), name)
        # The SVG icons are the mark: the forest tile and the lime flower, nothing else's logo.
        for name in ('bloom-icon.svg', 'favicon.svg'):
            svg = (public / name).read_text()
            self.assertIn('fill="#173b2e"', svg, name)
            self.assertIn('fill="#d9ee8c"', svg, name)

    def test_the_header_and_setup_screen_show_the_mark(self):
        mark = (ROOT / 'components/dashboard/bloom-mark.tsx').read_text()
        svg = (ROOT / 'public/bloom-icon.svg').read_text()
        # Same shapes as the favicon: every circle and the needle's outline.
        for shape in re.findall(r'<circle cx="([\d.]+)" cy="([\d.]+)" r="([\d.]+)"', svg)[5:]:
            self.assertIn('cx="%s" cy="%s" r="%s"' % shape, mark)
        self.assertIn(re.search(r'points="([^"]+)"', svg).group(1), mark)
        page = (ROOT / 'app/page.tsx').read_text()
        # Indentation-free: the header moved into the sticky block (b50-sticky).
        self.assertRegex(page, r'<span className="brand-icon">\s*<BloomMark size=\{42\} />')
        setup = (ROOT / 'components/dashboard/first-launch.tsx').read_text()
        self.assertIn('<BloomMark size={32} /> BloomGauge', setup)
        self.assertNotIn('Leaf', setup)


if __name__ == '__main__':
    unittest.main()
