"""Disk writes: Darkbloom's and the Mac's SSD writes, counted between reads."""

import plistlib
import types
import unittest
from pathlib import Path

import disk_writes
from disk_writes import DiskWrites, darkbloom_pids, is_darkbloom, parse_ssd_written
from history import History


def drive(written, media='APPLE SSD AP2048Z Media'):
    return {
        'IOObjectClass': 'IOBlockStorageDriver',
        'Statistics': {'Bytes (Write)': written, 'Bytes (Read)': 5},
        'IORegistryEntryChildren': [{'IOObjectClass': 'IOMedia', 'IORegistryEntryName': media}],
    }


def listing(*drives):
    return plistlib.dumps(list(drives))


class Reader:
    """Counters the test moves by hand."""

    def __init__(self):
        self.procs = {}
        self.mac = 0
        self.began = {}

    def process(self, pid):
        return self.procs.get(pid)

    def machine(self):
        return self.mac

    def started(self, pid):
        return self.began.get(pid)


def make(reader):
    store = types.SimpleNamespace(h=History(':memory:'))
    return DiskWrites(
        store,
        read_process=reader.process,
        read_mac=reader.machine,
        began=reader.started,
    )


PS = [{'pid': 10, 'name': 'darkbloom'}, {'pid': 11, 'name': 'Safari'}]
GB = 10**9


class ParseTests(unittest.TestCase):
    def test_andrews_mac_real_listing(self):
        # `ioreg -a -r -c IOBlockStorageDriver -d 2` on the M5 Pro, Oct 26 2026: the SSD, two
        # mounted disk images and an empty driver.
        data = (Path(__file__).parent / 'disk_writes_ioreg_fixture.xml').read_bytes()
        self.assertEqual(parse_ssd_written(data), 42784759119872)

    def test_internal_drive_only(self):
        data = listing(
            drive(40 * GB),
            drive(7 * GB, 'Apple Disk Image Media'),
            drive(3 * GB, 'Samsung T7 Media'),
        )
        self.assertEqual(parse_ssd_written(data), 40 * GB)

    def test_several_internal_drives_add_up(self):
        self.assertEqual(parse_ssd_written(listing(drive(4), drive(6))), 10)

    def test_other_ssd_name_falls_back_to_the_busiest_non_image(self):
        data = listing(
            drive(9, 'WDC PC SN730 Media'),
            drive(5, 'Samsung T7 Media'),
            drive(99, 'Apple UDIF read-only compressed (zlib) Media'),
        )
        self.assertEqual(parse_ssd_written(data), 9)

    def test_unreadable_is_none(self):
        self.assertIsNone(parse_ssd_written(b'not a plist'))
        self.assertIsNone(parse_ssd_written(plistlib.dumps({'a': 1})))
        self.assertIsNone(parse_ssd_written(listing({'Statistics': {}})))
        self.assertIsNone(parse_ssd_written(listing(drive(0))))
        self.assertIsNone(parse_ssd_written(listing(drive(7, 'Apple Disk Image Media'))))

    def test_darkbloom_names(self):
        self.assertTrue(is_darkbloom('darkbloom'))
        self.assertTrue(is_darkbloom('darkbloom-enclave'))
        self.assertFalse(is_darkbloom('Darkbloom Monitor'))
        self.assertFalse(is_darkbloom(None))
        rows = PS + [{'pid': 12, 'name': 'darkbloom-enclave'}, {'pid': '13', 'name': 'darkbloom'}]
        self.assertEqual(darkbloom_pids(rows), [10, 12])
        self.assertEqual(darkbloom_pids(None), [])


class ObserveTests(unittest.TestCase):
    def rows(self, d):
        with d.store.h.lock:
            return [tuple(r) for r in d.store.h.db.execute('SELECT * FROM disk_writes ORDER BY at')]

    def test_first_read_is_a_baseline_then_steps_are_deltas(self):
        r = Reader()
        d = make(r)
        r.procs, r.mac = {10: 500}, 1000
        self.assertIsNone(d.observe(1000, PS))
        r.procs, r.mac = {10: 800}, 1900
        self.assertEqual(d.observe(1060, PS), (300, 900))
        self.assertEqual(self.rows(d), [(1060, 60, 300, 900)])

    def test_restarted_darkbloom_counts_from_its_start(self):
        r = Reader()
        d = make(r)
        r.procs = {10: 500}
        d.observe(1000, PS)
        r.procs, r.began = {20: 70}, {20: 1030.0}  # new pid began since the last read
        got = d.observe(1060, [{'pid': 20, 'name': 'darkbloom'}])
        self.assertEqual(got[0], 70)

    def test_unseen_old_process_is_a_baseline(self):
        r = Reader()
        d = make(r)
        d.observe(1000, [])
        r.procs, r.began = {20: 9 * GB}, {20: 400.0}  # running long before the last read
        self.assertEqual(d.observe(1060, [{'pid': 20, 'name': 'darkbloom'}])[0], 0)
        r.procs = {20: 9 * GB + 5}
        self.assertEqual(d.observe(1120, [{'pid': 20, 'name': 'darkbloom'}])[0], 5)

    def test_unknown_start_is_not_counted(self):
        r = Reader()
        d = make(r)
        d.observe(1000, [])
        r.procs = {20: 100}
        self.assertEqual(d.observe(1060, [{'pid': 20, 'name': 'darkbloom'}])[0], 0)

    def test_no_darkbloom_is_zero_but_a_failed_ps_is_unknown(self):
        r = Reader()
        d = make(r)
        r.mac = 10
        d.observe(1000, PS)
        r.mac = 30
        self.assertEqual(d.observe(1060, [{'pid': 11, 'name': 'Safari'}]), (0, 20))
        r.mac = 50
        self.assertEqual(d.observe(1120, []), (None, 20))
        self.assertEqual(self.rows(d)[-1], (1120, 60, None, 20))

    def test_reboot_leaves_the_step_unknown(self):
        r = Reader()
        d = make(r)
        r.mac = 5000
        d.observe(1000, [])
        r.mac = 40
        self.assertIsNone(d.observe(1060, []))
        self.assertEqual(self.rows(d), [])

    def test_unreadable_mac_still_counts_darkbloom(self):
        r = Reader()
        d = make(r)
        r.procs, r.mac = {10: 1}, None
        d.observe(1000, PS)
        r.procs = {10: 11}
        self.assertEqual(d.observe(1060, PS), (10, None))


class ReportTests(unittest.TestCase):
    def test_sums_the_last_24_hours_only(self):
        d = make(Reader())
        now = 10 * 86400
        for at, secs, dark, mac in (
            (now - 90000, 60, 7, 70),  # before the window
            (now - 3600, 60, 2 * GB, 20 * GB),
            (now - 60, 60, 3 * GB, 30 * GB),
        ):
            d.store.h.db.execute('INSERT INTO disk_writes VALUES(?,?,?,?)', (at, secs, dark, mac))
        got = d.report(now)
        self.assertEqual(got['darkbloomBytes'], 5 * GB)
        self.assertEqual(got['macBytes'], 50 * GB)
        self.assertEqual(got['countedSeconds'], 120)
        self.assertEqual(got['heavyBytes'], disk_writes.HEAVY_BYTES)
        self.assertTrue(got['available'])

    def test_a_step_across_the_window_start_is_cut(self):
        d = make(Reader())
        now = 10 * 86400
        # 100 s step ending 25 s into the window: a quarter of it is inside.
        d.store.h.db.execute(
            'INSERT INTO disk_writes VALUES(?,?,?,?)', (now - 86400 + 25, 100, 400, 800)
        )
        got = d.report(now)
        self.assertEqual((got['darkbloomBytes'], got['macBytes']), (100, 200))
        self.assertEqual(got['countedSeconds'], 25)

    def test_nothing_counted_yet_is_null(self):
        got = make(Reader()).report(1000)
        self.assertIsNone(got['darkbloomBytes'])
        self.assertIsNone(got['macBytes'])
        self.assertEqual(got['countedSeconds'], 0)

    def test_unknown_parts_stay_null(self):
        d = make(Reader())
        d.store.h.db.execute('INSERT INTO disk_writes VALUES(?,?,?,?)', (990, 60, None, 5))
        got = d.report(1000)
        self.assertIsNone(got['darkbloomBytes'])
        self.assertEqual(got['macBytes'], 5)

    def test_disabled_reports_unavailable(self):
        d = make(Reader())
        d.enabled = False
        self.assertEqual(d.report(1000), {'available': False})


if __name__ == '__main__':
    unittest.main()
