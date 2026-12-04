"""Numbers that are written twice, in Python and in TypeScript, must stay the same (the 1.63
consistency audit found OWN_CLASS_MAX and SCALE_MAX, the Standard hold and the busy line with no
test tying the copies together). Each case reads the TS file's number and compares."""

import json
import pathlib
import re
import unittest

import demand_baselines
import expected_pay
import first_request
import network_evidence
import pay_now
import switch_rules

ROOT = pathlib.Path(__file__).resolve().parent.parent


def ts_number(path, name):
    """The number a `export const NAME = <number>` (or `const NAME = ...;`) line in a TS file writes."""
    text = (ROOT / path).read_text()
    found = re.search(r'\b%s\s*(?::[^=]+)?=\s*([0-9][0-9_.* ]*)\s*;' % re.escape(name), text)
    if not found:
        raise AssertionError('%s: no number for %s' % (path, name))
    return eval(found.group(1).replace('_', ''), {'__builtins__': {}})  # digits, '*' and spaces only


class SharedConstants(unittest.TestCase):
    def test_demand_per_mac_bins(self):
        # Analysis' Your Mac rows by demand per Mac: the same eight bins on both sides.
        text = (ROOT / 'lib/analysis-compare.ts').read_text()
        found = re.search(r'export const WORTH_EDGES[^=]*=\s*\[([^\]]*)\]', text)
        edges = tuple(float(x) for x in found.group(1).replace('\n', ' ').split(',') if x.strip())
        self.assertEqual(edges, demand_baselines.WORTH_EDGES)

    def test_pay_epoch(self):
        # Analysis' Your Mac bands and the expected pay both start at Darkbloom's spam fix.
        self.assertEqual(expected_pay.EPOCH, ts_number('lib/analysis-compare.ts', 'PAY_EPOCH'))

    def test_busy_line(self):
        self.assertEqual(first_request.BUSY_PRESSURE, ts_number('lib/switch-rules.ts', 'BUSY_FROM'))

    def test_pay_now_cap_on_a_model_the_mac_does_not_serve(self):
        self.assertEqual(pay_now.SCALE_MAX, ts_number('lib/pay-zones.ts', 'OWN_CLASS_MAX'))

    def test_the_final_check(self):
        # Standard's hold (STANDARD_HOLD) went with the home model in 1.66; the final check stays.
        self.assertEqual(switch_rules.WINDOW_SECONDS, ts_number('lib/manager-watch.ts', 'FINAL_CHECK_SECONDS'))

    def test_peer_floor_in_every_python_copy(self):
        self.assertEqual(network_evidence.MIN_PROVIDERS, 5)
        for module, name in (('guardian_report', 'PEER_MIN_MACS'), ('stall_recovery', 'PEER_MIN_PEERS')):
            try:
                value = getattr(__import__(module), name)
            except ImportError:  # the public build has no Guardian
                continue
            self.assertEqual(value, network_evidence.MIN_PROVIDERS, module)

    def test_kept_busy_peaks_read_the_traffic_history_the_way_the_hero_does(self):
        # Two screens fetch /api/traffic-history in the same 30-day, 10-hour chunks; the
        # percentile differs on purpose (Kept busy: 0.9 of busy stretches, the hero's top: 0.99).
        self.assertEqual(
            ts_number('lib/pay-estimate.ts', 'PEAK_HISTORY_SECONDS'),
            ts_number('lib/hero-traffic.ts', 'TOP_HISTORY_SECONDS'),
        )
        self.assertEqual(
            ts_number('lib/pay-estimate.ts', 'PEAK_CHUNK_SECONDS'),
            ts_number('lib/hero-traffic.ts', 'TOP_CHUNK_SECONDS'),
        )

    def test_a_hardware_class_reads_the_same_in_every_python_screen(self):
        # lib/optimizer-manager.test.mjs pins the TS side on the same file.
        import autopilot_advice
        import guardian_fit
        import manager

        cases = json.loads((pathlib.Path(__file__).parent / 'class_label_cases.json').read_text())['cases']
        for cell, label in cases:
            self.assertEqual(manager.cell_text(cell), label, cell)
            self.assertEqual(guardian_fit.cell_name(cell), label, cell)
            self.assertEqual(autopilot_advice._cell_name(cell), label, cell)


if __name__ == '__main__':
    unittest.main()
