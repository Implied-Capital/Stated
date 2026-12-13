from dataclasses import replace
from datetime import date, timedelta
import unittest

try:
    import numpy as np
    import scipy
except ImportError:
    np = None
else:
    from stated.risk.option_filter import OptionFilter, Quote, Strip


@unittest.skipIf(np is None, "install the risk extra")
class OptionFilterTests(unittest.TestCase):
    def reading(self, i, skew=.4, width=.1):
        day = str(date(2020, 1, 1) + timedelta(days=i))
        near = Quote(Strip(day+"T16:00:00Z", 7, .0007, .0007), width)
        far = Quote(Strip(day+"T16:00:00Z", 21, .0021, .0021, skew), width)
        return day+"T21:00:00Z", near, far

    def test_only_completed_outcomes_and_no_lookahead(self):
        model = OptionFilter()
        for i in range(23):
            close, near, far = self.reading(i)
            r = None if i == 1 else -.02
            result = model.update(close, r, .0021, front=near, back=far)
            self.assertEqual(result.observations, int(i == 22))
            if i < 22:
                self.assertAlmostEqual(result.market, 1.)
        self.assertGreater(result.market, 1.)
        self.assertAlmostEqual(result.tilt, 0.)
        close, _, _ = self.reading(23)
        result = model.update(close, .03, .0021)
        self.assertEqual((result.market, result.tilt, result.stocks), (1., 0., {}))

    def test_dampen_put_richness_and_ignore_missing_wings(self):
        def issue(skew, width=.02, wings=True):
            model = OptionFilter()
            for i in range(65):
                close, near, far = self.reading(i)
                model.update(close, .01*(-1)**i, .0021, front=near, back=far)
            close, near, far = self.reading(65, skew, width)
            return model.update(close, .01, .0021, front=near, back=replace(far, wings=wings))

        usual, rich = issue(.4), issue(.6)
        self.assertAlmostEqual(usual.tilt, 0.)
        self.assertAlmostEqual(usual.market, rich.market)
        self.assertGreater(rich.tilt, 0.)
        self.assertLess(rich.tilt, .2*rich.slope)
        self.assertLessEqual(rich.slope, .5)
        self.assertLess(issue(.6, 1.).tilt, rich.tilt)
        self.assertAlmostEqual(issue(.2).tilt, -rich.tilt)
        self.assertEqual(issue(.6, wings=False).tilt, 0.)
        self.assertLessEqual(issue(100.).tilt, .10)

    def test_stock_updates_follow_tenor_and_stable_id(self):
        model = OptionFilter()
        for i in range(8):
            close, quote, _ = self.reading(i)
            names = {"A": quote, "B": quote, "C": quote}
            signals = model.update(close, None, .0021, stocks=names,
                                   daily=dict.fromkeys(names, .0001), monthly=dict.fromkeys(names, .0021),
                                   returns={"A": .02, "B": .001})
            if i < 7:
                self.assertEqual(signals.stocks["A"], signals.stocks["B"])
        self.assertLess(signals.stocks["B"][1], signals.stocks["C"][1])
        self.assertLess(signals.stocks["C"][1], signals.stocks["A"][1])
        self.assertLess(signals.stocks["A"][0], 7/21)

    def test_reject_invalid_inputs_without_advancing(self):
        m = OptionFilter()
        close, near, far = self.reading(0)
        for args in [dict(front=near), dict(front=near, back=self.reading(1)[2]),
                     dict(front=replace(near, spread=-1.), back=far), dict(stocks={"X": near}),
                     dict(returns={"X": float("nan")})]:
            with self.assertRaises(ValueError):
                m.update(close, 0., .002, **args)
        m.update(close, None, .002)
        with self.assertRaises(ValueError):
            m.update(close, .02, .002)
