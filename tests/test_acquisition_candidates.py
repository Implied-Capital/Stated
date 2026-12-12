from datetime import datetime, timedelta
import unittest

try:
    import numpy as np
    import pandas as pd
except ImportError:
    np = None
else:
    from stated.risk.acquisition_candidates import EASTERN, Filing, announcements, followups, target_windows


@unittest.skipIf(np is None, "install the risk extra")
class Candidates(unittest.TestCase):
    def setUp(self):
        self.first = datetime(2025, 1, 1, 12, tzinfo=EASTERN)
        self.span = {"a": (self.first.date(), self.first.date() + timedelta(days=365))}

    def filing(self, day, form="8-K", item="8.01", cik="a"):
        return Filing(cik, str(day), form, self.first + timedelta(days=day), frozenset([item]))

    def test_quiet_periods_include_suppressed_days_without_documents(self):
        for form, item, limit in [("425", "7.01", 120), ("DEFA14A", "1.01", 120), ("DEFA14A", "8.01", 20)]:
            with self.subTest(form=form, item=item):
                days = [-8, 0, limit, 2 * limit + 1]
                filings = [f for d in days for f in (self.filing(d, form), self.filing(d, item=item))]
                catalog = {str(d): [str(d)] for d in days[1:]}
                job, = announcements(reversed(filings), catalog, self.span)
                self.assertEqual(job.documents, (str(days[-1]),))

    def test_adjacent_days_and_filer(self):
        filings = [self.filing(0, "SC TO-T"), self.filing(0, item="2.01"), self.filing(0, cik="b")]
        filings.extend(self.filing(i) for i in (-2, -1, 1, 2))
        catalog = {str(i): [str(i)] for i in range(-2, 3)}
        job, = announcements(filings, catalog, self.span)
        self.assertEqual(job.documents, ("-1", "1"))
        self.assertEqual(job.key, "a_20250101")
        self.assertEqual(job.selection()["trigger"]["form"], "SC TO-T")

    def test_followups_use_trading_closes_and_exclude_announcement_days(self):
        dates = np.arange("2024-12-31", "2025-01-10", dtype="datetime64[D]")
        events = pd.DataFrame([dict(cik="a", key=str(i), accepted=self.first + timedelta(days=i),
                                    event=kind, role="target", acquirer="buyer")
                               for i, kind in [(0, "agreement"), (4, "ended")]])
        filings = [self.filing(i, item="1.02") for i in range(6)]
        filings.append(Filing("a", "late", "8-K", self.first.replace(hour=16), frozenset(["1.01"])))
        catalog = {f.accession: [f.accession] for f in filings}
        jobs = followups(filings, catalog, dates, target_windows(events, dates), {"a_20250102"})
        self.assertEqual([(j.key, j.documents) for j in jobs],
                         [("a_20250101f", ("late",)), ("a_20250103f", ("2",)), ("a_20250104f", ("3",))])

    def test_transaction_forms_and_membership_margin(self):
        for form in ("425", "DEFA14A", "SC TO-C", "SC14D9C", "SC TO-T", "SC 14D9",
                     "PREM14A", "DEFM14A", "PREM14C", "DEFM14C", "SC 13E3", "DEF 14A", "8-K/A"):
            with self.subTest(form=form):
                filings = [self.filing(-5, form), self.filing(-5)]
                jobs = list(announcements(filings, {"-5": ["report"]}, self.span))
                self.assertEqual(len(jobs), int(form not in {"DEF 14A", "8-K/A"}))
        for day in (-6, 370):
            filings = [self.filing(day, "425"), self.filing(day)]
            self.assertFalse(list(announcements(filings, {str(day): ["report"]}, self.span)))

    def test_unmatched_form_does_not_postpone_the_next_announcement(self):
        filings = [self.filing(0, "425"), self.filing(0, item="2.01"),
                   self.filing(4, "PREM14A"), self.filing(4)]
        job, = announcements(filings, {"0": ["close"], "4": ["report"]}, self.span)
        self.assertEqual(job.documents, ("report",))

    def test_only_signed_targets_open_windows_and_amendments_keep_the_limit(self):
        dates = np.arange("2024-12-31", "2027-01-01", dtype="datetime64[D]")

        def event(i, kind, role, buyer):
            return dict(cik="a", key=str(i) + ("f" if i > 2 else ""), accepted=self.first + timedelta(days=i),
                        event=kind, role=role, acquirer=buyer, cash_per_share=10, exchange_ratio=None,
                        stock_value_per_share=None)

        rows = [event(0, "agreement", "acquirer", "X"), event(1, "offer", "target", "X"),
                event(2, "agreement", "target", "X"), event(8, "change", "target", "X")]
        self.assertEqual(list(target_windows(pd.DataFrame(rows), dates)),
                         [("a", 3, 9), ("a", 9, 503)])
        rows.append(event(12, "agreement", "target", "Y"))
        self.assertEqual(list(target_windows(pd.DataFrame(rows), dates)),
                         [("a", 3, 9), ("a", 9, 13), ("a", 13, 513)])
