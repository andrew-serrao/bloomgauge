import unittest

import expected_pay as ep


class MiddleTests(unittest.TestCase):
    def test_the_middle_half_inside_the_band(self):
        ratios = [0.2, 0.5, 0.8, 0.9, 1.0, 1.1, 1.2, 1.5, 2.0, 3.0, 4.0]
        band = ep.band_of(ratios, ep.RATE_PRIOR)
        low, high = ep.middle_of(ratios, band)
        self.assertEqual((low, high), (0.8, 2.0))
        self.assertTrue(band[0] <= low <= high <= band[1])

    def test_none_under_band_hours(self):
        ratios = [1.0] * (ep.BAND_HOURS - 1)
        self.assertIsNone(ep.middle_of(ratios, ep.band_of(ratios)))

    def test_clamped_to_the_band(self):
        ratios = [5.0] * 12
        self.assertEqual(ep.middle_of(ratios, (0.5, 3.0)), (3.0, 3.0))


if __name__ == '__main__':
    unittest.main()
