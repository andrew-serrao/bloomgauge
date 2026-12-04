"""Whole-Mac power in the telemetry helper (native/telemetry.m): which SMC key is read, and the
survey a Mac with no reading sends. Beta 53, from a Mac Studio M5 Ultra whose PSTR and PDTR read
0 W (mactop #96, #98): the Energy page waited for a sensor forever.

The helper's own functions run against fake SMC readings: a harness includes telemetry.m with its
main renamed, so what is tested is the shipped code."""

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import tempfile
import unittest

import diagnostics

NATIVE = Path(__file__).resolve().parent
SOURCE = NATIVE / 'telemetry.m'
FLAGS = ['-O2', '-mmacosx-version-min=14.0', '-fobjc-arc', '-framework', 'Foundation']
FLAGS += ['-framework', 'IOKit']

HARNESS = r"""
#define main telemetry_main
#include "%s"
#undef main
static NSDictionary *table;
static SMCReading fake(const char *key){
 NSDictionary *row=table[@(key)];SMCReading none={NO,0,NAN};if(!row)return none;
 NSString *type=row[@"type"];id value=row[@"value"];
 return (SMCReading){YES,keycode(type.UTF8String),[value isKindOfClass:NSNumber.class]?[value doubleValue]:NAN};
}
int main(void){@autoreleasepool{
 NSData *in=[NSFileHandle.fileHandleWithStandardInput readDataToEndOfFile];
 NSDictionary *job=[NSJSONSerialization JSONObjectWithData:in options:0 error:NULL];
 table=job[@"readings"];NSMutableDictionary *out=[NSMutableDictionary dictionary];
 if(job[@"source"]){
  out[@"source"]=sourceFor([job[@"source"][@"desktop"] boolValue],job[@"source"][@"reported"]);
 }else if(job[@"battery"]){
  id battery=job[@"battery"][@"service"],sources=job[@"battery"][@"sources"];
  NSString *chip=job[@"battery"][@"chip"]?:@"Apple M5 Pro";
  DesktopCheck c=desktopFrom(battery==NSNull.null?nil:battery,sources==NSNull.null?nil:sources,chip.UTF8String);
  out[@"desktop"]=@(c.desktop);out[@"by"]=@(c.by);
 }else if(job[@"decode"]){
  NSArray *bytes=job[@"decode"][@"bytes"];uint8_t b[32]={0};for(NSUInteger i=0;i<bytes.count&&i<32;i++)b[i]=[bytes[i] intValue];
  out[@"decoded"]=number(decodeSMC(keycode([job[@"decode"][@"type"] UTF8String]),b));
 }else{
  SystemPower p=systemPower([job[@"desktop"] boolValue],fake);
  out[@"watts"]=number(p.watts);out[@"key"]=p.key?@(p.key):(id)NSNull.null;out[@"survey"]=powerSurvey(fake);
 }
 NSData *json=[NSJSONSerialization dataWithJSONObject:out options:0 error:NULL];fwrite(json.bytes,1,json.length,stdout);
}return 0;}
"""


def row(value, type_='flt '):
    return {'type': type_, 'value': value}


@unittest.skipUnless(shutil.which('clang') or os.path.exists('/usr/bin/clang'), 'clang required')
class PowerKeyTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.TemporaryDirectory()
        source = Path(cls.tmp.name) / 'harness.m'
        source.write_text(HARNESS % SOURCE)
        cls.binary = Path(cls.tmp.name) / 'harness'
        built = subprocess.run(
            ['/usr/bin/clang', *FLAGS, str(source), '-o', str(cls.binary)],
            capture_output=True,
            text=True,
        )
        if built.returncode:
            raise AssertionError(built.stderr)

    @classmethod
    def tearDownClass(cls):
        cls.tmp.cleanup()

    def run_job(self, job):
        done = subprocess.run(
            [str(self.binary)], input=json.dumps(job), capture_output=True, text=True, timeout=30
        )
        self.assertEqual(done.returncode, 0, done.stderr)
        return json.loads(done.stdout)

    def power(self, readings, desktop=True):
        return self.run_job({'readings': readings, 'desktop': desktop})

    def test_pstr_is_first_and_wins_when_it_reads(self):
        got = self.power({'PSTR': row(42.5), 'PDTR': row(40.0), 'PD0R': row(39.0)})
        self.assertEqual((got['key'], round(got['watts'], 1)), ('PSTR', 42.5))

    def test_mac_studio_m5_ultra_falls_back_to_the_dc_in_rail(self):
        # mactop #96, measured on this hardware: PSTR and PDTR read 0 W, PD0R follows the load.
        for watts in (27.4, 181.1):
            got = self.power({'PSTR': row(0.0), 'PDTR': row(0.0), 'PD0R': row(watts)})
            self.assertEqual((got['key'], round(got['watts'], 1)), ('PD0R', watts))

    def test_dc_in_is_used_when_the_rail_is_the_only_one_present(self):
        got = self.power({'PDTR': row(55.0)})
        self.assertEqual((got['key'], got['watts']), ('PDTR', 55.0))

    def test_an_implausible_reading_is_skipped_for_the_next_key(self):
        for bad in (0.0, -3.0, 1000.5, 5e9, None):
            with self.subTest(bad=bad):
                got = self.power({'PSTR': row(bad), 'PDTR': row(61.0)})
                self.assertEqual((got['key'], got['watts']), ('PDTR', 61.0))
        # The cap stays 1000 W: an Ultra can draw several hundred.
        self.assertEqual(self.power({'PSTR': row(1000.0)})['key'], 'PSTR')
        self.assertEqual(self.power({'PSTR': row(412.0)})['watts'], 412.0)

    def test_a_mac_with_a_battery_never_reads_the_dc_in_keys(self):
        # DC in includes charging the battery; PSTR alone is the system there.
        got = self.power({'PSTR': row(0.0), 'PDTR': row(70.0), 'PD0R': row(68.0)}, desktop=False)
        self.assertIsNone(got['key'])
        self.assertIsNone(got['watts'])

    def test_no_reading_anywhere_is_null_not_zero(self):
        got = self.power({})
        self.assertEqual((got['key'], got['watts'], got['survey']), (None, None, []))

    def test_survey_lists_only_the_candidate_keys_present_with_their_type(self):
        got = self.power(
            {
                'PSTR': row(0.0),
                'PDTR': row(0.0),
                'PD0R': row(-0.0004, 'flt '),
                'PPBR': row(3.25678, 'sp78'),
                'PZD1': {'type': 'ui32', 'value': 7},
                'XXXX': row(5.0),
                'TC0P': row(40.0),
            }
        )
        self.assertEqual(
            got['survey'],
            [
                {'key': 'PSTR', 'type': 'flt', 'value': 0.0},
                {'key': 'PDTR', 'type': 'flt', 'value': 0.0},
                {'key': 'PD0R', 'type': 'flt', 'value': -0.0},
                {'key': 'PPBR', 'type': 'sp78', 'value': 3.257},
                {'key': 'PZD1', 'type': 'ui32', 'value': 7.0},
            ],
        )

    def test_survey_keeps_a_key_whose_type_is_not_decoded_with_a_null_value(self):
        got = self.power({'PD0R': {'type': 'ioft', 'value': None}, 'PSTR': {'type': 'ch8*'}})
        self.assertEqual(
            got['survey'],
            [
                {'key': 'PSTR', 'type': 'ch8*', 'value': None},
                {'key': 'PD0R', 'type': 'ioft', 'value': None},
            ],
        )

    def test_a_mac_with_no_battery_names_an_unreadable_power_source_ac(self):
        # energy.py takes only AC, battery and UPS readings; a desktop macOS won't name is on the wall.
        for desktop, reported, expected in (
            (True, 'Unknown', 'AC Power'),
            (False, 'Unknown', 'Unknown'),
            (True, 'AC Power', 'AC Power'),
            (True, 'UPS Power', 'UPS Power'),
            (True, 'Battery Power', 'Battery Power'),
            (False, 'Battery Power', 'Battery Power'),
        ):
            with self.subTest(desktop=desktop, reported=reported):
                got = self.run_job(
                    {'readings': {}, 'source': {'desktop': desktop, 'reported': reported}}
                )
                self.assertEqual(got['source'], expected)

    def desktop(self, battery=None, sources=None, chip='Apple M5 Pro'):
        job = {'service': battery, 'sources': sources, 'chip': chip}
        got = self.run_job({'readings': {}, 'battery': job})
        return got['desktop'], got['by']

    def test_an_installed_battery_is_a_laptop_and_keeps_pstr_alone(self):
        # This MacBook Pro's AppleSmartBattery and power-source list, as macOS 27 reports them.
        laptop = [{'Type': 'InternalBattery', 'Is Present': True, 'Name': 'InternalBattery-0'}]
        installed = {'BatteryInstalled': True}
        self.assertEqual(self.desktop(installed, laptop), (False, 'battery-installed'))
        self.assertEqual(self.desktop(installed, None), (False, 'battery-installed'))
        # A service that doesn't say, or says no, still loses to a present internal battery.
        for battery in ({}, {'BatteryInstalled': False}, None):
            with self.subTest(battery=battery):
                self.assertEqual(self.desktop(battery, laptop), (False, 'internal-battery'))
        # Only an explicit false clears a listed internal battery.
        for entry in ({'Type': 'InternalBattery'}, {'Type': 'InternalBattery', 'Is Present': 1}):
            with self.subTest(entry=entry):
                self.assertEqual(self.desktop(None, [entry]), (False, 'internal-battery'))

    def test_a_battery_service_with_no_battery_installed_is_a_desktop(self):
        # Beta 57: a Mac Studio M5 Ultra on macOS 27 (report 019cd938, 1.36.74) surveyed PSTR 0 W,
        # PDTR 0 W, PD0R 274 W: the DC-in keys were never tried, so it counted as a laptop.
        for battery in ({'BatteryInstalled': False}, {}, {'BatteryInstalled': 1}):
            with self.subTest(battery=battery):
                self.assertEqual(self.desktop(battery, []), (True, 'battery-not-installed'))
        absent = [{'Type': 'InternalBattery', 'Is Present': False}]
        self.assertEqual(self.desktop(None, absent), (True, 'no-battery'))
        self.assertEqual(
            self.desktop({'BatteryInstalled': False}, absent), (True, 'battery-not-installed')
        )
        studio = {'PSTR': row(0.0), 'PDTR': row(0.0), 'PD0R': row(274.479)}
        self.assertEqual(self.power(studio, desktop=True)['key'], 'PD0R')

    def test_an_ultra_chip_is_a_desktop_whatever_a_battery_test_says(self):
        # Ultra chips ship only in a Mac Studio or Mac Pro: a battery there is a misreading, and
        # the code keeps which test misread so a diagnostics file shows it.
        laptop = [{'Type': 'InternalBattery', 'Is Present': True}]
        for chip in ('Apple M5 Ultra', 'Apple M1 Ultra', 'Apple M3 Ultra'):
            with self.subTest(chip=chip):
                self.assertEqual(
                    self.desktop({'BatteryInstalled': True}, laptop, chip),
                    (True, 'ultra-chip-battery-installed'),
                )
                self.assertEqual(
                    self.desktop(None, laptop, chip), (True, 'ultra-chip-internal-battery')
                )
                self.assertEqual(self.desktop(None, None, chip), (True, 'no-battery'))
        for chip in ('Apple M5 Max', 'Apple M5', 'Apple Silicon', 'Ultra'):
            with self.subTest(chip=chip):
                self.assertEqual(self.desktop(None, laptop, chip), (False, 'internal-battery'))

    def test_no_battery_anywhere_is_a_desktop_even_with_a_ups(self):
        self.assertEqual(self.desktop(None, None), (True, 'no-battery'))
        self.assertEqual(self.desktop(None, []), (True, 'no-battery'))
        ups = [{'Type': 'UPS', 'Is Present': True}, 'junk', {'Type': 7}]
        self.assertEqual(self.desktop(None, ups), (True, 'no-battery'))

    def test_decoding_the_smc_types(self):
        for type_, data, expected in (
            ('flt ', [0x66, 0x66, 0xDB, 0x41], 27.4),  # little-endian float, as on Apple Silicon
            ('sp78', [0x19, 0x80], 25.5),
            ('sp78', [0xFF, 0x00], -1.0),
            ('fpe2', [0x00, 0x0A], 2.5),
            ('ui8 ', [200], 200.0),
            ('ui16', [0x01, 0x02], 258.0),
            ('ui32', [0x00, 0x01, 0x00, 0x00], 65536.0),
            ('ui32', [0xFF, 0xFF, 0xFF, 0xFF], 4294967295.0),
        ):
            with self.subTest(type=type_, data=data):
                got = self.run_job({'readings': {}, 'decode': {'type': type_, 'bytes': data}})
                self.assertAlmostEqual(got['decoded'], expected, places=1)
        got = self.run_job({'readings': {}, 'decode': {'type': 'hex_', 'bytes': [1, 2]}})
        self.assertIsNone(got['decoded'])


class SourceTests(unittest.TestCase):
    """The key lists live in the helper; the report side must name the same ones."""

    def keys(self, name):
        text = SOURCE.read_text()
        body = re.search(r'static const char \*' + name + r'\[\]=\{([^}]*)\}', text).group(1)
        return re.findall(r'"(\w{4})"', body)

    def test_the_survey_includes_every_key_the_reading_tries(self):
        self.assertEqual(self.keys('powerKeys'), ['PSTR', 'PDTR', 'PD0R'])
        self.assertTrue(set(self.keys('powerKeys')) <= set(self.keys('surveyKeys')))
        self.assertEqual(len(self.keys('surveyKeys')), len(set(self.keys('surveyKeys'))))

    def test_the_report_allows_exactly_the_keys_the_helper_reads(self):
        self.assertEqual(self.keys('powerKeys'), list(diagnostics.POWER_KEYS))
        self.assertEqual(self.keys('surveyKeys'), list(diagnostics.POWER_SURVEY_KEYS))

    def test_the_diagnostics_file_knows_every_battery_test_the_helper_names(self):
        body = re.search(r'static DesktopCheck desktopFrom\(.*?\n\}', SOURCE.read_text(), re.S)
        named = set(re.findall(r'"([a-z][a-z-]*)"', body.group(0)))
        self.assertEqual(named, set(diagnostics.DESKTOP_TESTS))

    def test_the_build_compiles_the_helper_with_the_flags_these_tests_use(self):
        build = (NATIVE / 'build-app.sh').read_text()
        line = next(l for l in build.splitlines() if 'native/telemetry.m' in l and 'clang' in l)
        for flag in FLAGS:
            self.assertIn(flag, line)


@unittest.skipUnless(os.path.exists('/usr/bin/clang'), 'clang required')
class HelperOutputTests(unittest.TestCase):
    """One real run of the built helper: whatever this Mac is, the line carries the fields."""

    def test_one_reading_names_its_key_or_carries_the_survey(self):
        with tempfile.TemporaryDirectory() as tmp:
            binary = Path(tmp) / 'telemetry'
            built = subprocess.run(
                ['/usr/bin/clang', *FLAGS, str(SOURCE), '-o', str(binary)],
                capture_output=True,
                text=True,
            )
            self.assertEqual(built.returncode, 0, built.stderr)
            done = subprocess.run(
                [str(binary), 'once'], capture_output=True, text=True, timeout=60
            )
        self.assertEqual(done.returncode, 0, done.stderr)
        line = json.loads(done.stdout.splitlines()[0])
        self.assertIn('systemPowerKey', line)
        self.assertIs(type(line['desktop']), bool)
        self.assertIn(line['desktopBy'], diagnostics.DESKTOP_TESTS)
        desktop = line['desktopBy'] not in ('battery-installed', 'internal-battery')
        self.assertEqual(line['desktop'], desktop)
        if line['systemWatts'] is not None:
            self.assertIn(line['systemPowerKey'], diagnostics.POWER_KEYS)
            self.assertGreater(line['systemWatts'], 0)
            self.assertNotIn('powerSurvey', line)
        else:
            self.assertIsNone(line['systemPowerKey'])
            self.assertIsInstance(line['powerSurvey'], list)


if __name__ == '__main__':
    unittest.main()
