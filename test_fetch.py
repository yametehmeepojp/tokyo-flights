import unittest
from datetime import date

import fetch

CFG = {
    "regions": [
        {"name": "台湾", "countries": ["TW"], "probe": ["TPE"]},
        {"name": "北海道", "cities": ["SPK", "HKD"], "probe": ["SPK"]},
    ]
}
TODAY = date(2026, 12, 10)


def item(**kw):
    base = {"destination": "TPE", "origin_airport": "NRT", "destination_airport": "TPE",
            "price": 32000, "airline": "CI", "flight_number": "101",
            "departure_at": "2027-01-10T09:00:00+09:00", "return_at": "2027-01-17T14:00:00+08:00",
            "transfers": 0, "return_transfers": 1,
            "link": "/search/TYO1001TPE17011?search_date=08122026"}
    base.update(kw)
    return base


class DateTest(unittest.TestCase):
    def test_month_list_crosses_year(self):
        self.assertEqual(fetch.month_list(TODAY, 3), ["2026-12", "2027-01", "2027-02"])

    def test_next_month(self):
        self.assertEqual(fetch.next_month("2026-12"), "2027-01")
        self.assertEqual(fetch.next_month("2027-05"), "2027-06")

    def test_search_age(self):
        self.assertEqual(fetch.search_age_days("x?search_date=08122026", TODAY), 2)
        self.assertIsNone(fetch.search_age_days("", TODAY))
        self.assertIsNone(fetch.search_age_days("search_date=32132026", TODAY))


class NormalizeTest(unittest.TestCase):
    def test_ok(self):
        o = fetch.normalize(item(), TODAY)
        self.assertEqual((o["dest"], o["d1"], o["d2"], o["price"], o["age"]),
                         ("TPE", "2027-01-10", "2027-01-17", 32000, 2))

    def test_missing_return_dropped(self):
        self.assertIsNone(fetch.normalize(item(return_at=None), TODAY))

    def test_keep_stay_bounds(self):
        end = date(2027, 6, 10)
        o = fetch.normalize(item(), TODAY)                      # 7 天
        self.assertTrue(fetch.keep(o, TODAY, end, 5, 15))
        short = fetch.normalize(item(return_at="2027-01-14"), TODAY)   # 4 天
        self.assertFalse(fetch.keep(short, TODAY, end, 5, 15))
        edge = fetch.normalize(item(return_at="2027-01-25"), TODAY)    # 15 天
        self.assertTrue(fetch.keep(edge, TODAY, end, 5, 15))
        past = fetch.normalize(item(departure_at="2026-12-01", return_at="2026-12-08"), TODAY)
        self.assertFalse(fetch.keep(past, TODAY, end, 5, 15))


class DirectTest(unittest.TestCase):
    def test_direct_ok(self):
        both = fetch.normalize(item(return_transfers=0), TODAY)
        ret1 = fetch.normalize(item(), TODAY)                       # 回程转 1 次
        out1 = fetch.normalize(item(transfers=1, return_transfers=0), TODAY)
        unknown = fetch.normalize(item(transfers=None, return_transfers=0), TODAY)
        on, off = {"direct_only": True}, {}
        self.assertTrue(fetch.direct_ok(both, on))
        self.assertFalse(fetch.direct_ok(ret1, on))
        self.assertFalse(fetch.direct_ok(out1, on))
        self.assertFalse(fetch.direct_ok(unknown, on))
        self.assertTrue(fetch.direct_ok(ret1, off))

    def test_api_base(self):
        cfg = {"origin": "TYO", "currency": "jpy"}
        self.assertEqual(fetch.api_base(cfg)["direct"], "false")
        self.assertEqual(fetch.api_base(dict(cfg, direct_only=True))["direct"], "true")


class RegionTest(unittest.TestCase):
    def test_by_country_and_city(self):
        self.assertEqual(fetch.region_of("KHH", CFG, {"KHH": "TW"}), "台湾")
        self.assertEqual(fetch.region_of("HKD", CFG, {"HKD": "JP"}), "北海道")
        self.assertIsNone(fetch.region_of("FUK", CFG, {"FUK": "JP"}))


class SummaryTest(unittest.TestCase):
    def test_best_and_by_month(self):
        a = fetch.normalize(item(price=40000), TODAY)
        b = fetch.normalize(item(price=30000, departure_at="2027-02-01", return_at="2027-02-08"), TODAY)
        c = fetch.normalize(item(price=35000), TODAY)
        s = fetch.summarize([a, b, c], ["2027-01", "2027-02"])["TPE"]
        self.assertEqual(s["best"]["price"], 30000)
        self.assertEqual(s["by_month"]["2027-01"]["price"], 35000)


class LinkTest(unittest.TestCase):
    def test_links(self):
        ls = dict(fetch.links(fetch.normalize(item(), TODAY)))
        self.assertIn("/nrt/tpe/270110/270117/", ls["Skyscanner"])
        self.assertIn("ddate=2027-01-10", ls["Trip.com"])
        self.assertTrue(ls["Aviasales"].startswith("https://www.aviasales.com/search/"))


GW = {"name": "GW", "start": "2027-05-01", "end": "2027-05-05", "lead_max_days": 3,
      "return_offsets": [-1, 0, 1], "leave_max_days": 10, "dest": "all"}
CNY = {"name": "春节", "eve": "2027-02-05", "return_offsets": [-1, 0, 1],
       "leave_max_days": 10, "dest": ["DLC"]}
NEWYEAR = {"name": "元旦", "start": "2026-12-30", "end": "2027-01-03", "lead_max_days": 4,
           "return_offsets": [-1, 0, 1], "leave_max_days": 10, "dest": "all"}
JP_OFF = {"2027-04-29", "2027-05-03", "2027-05-04", "2027-05-05", "2027-02-11",
          "2026-12-30", "2026-12-31", "2027-01-01"}


class HolidayTest(unittest.TestCase):
    def test_visible_window(self):
        oct1 = {"start": "2027-10-01", "end": "2027-10-07"}
        self.assertFalse(fetch.holiday_visible(oct1, date(2027, 1, 31), 242))
        self.assertTrue(fetch.holiday_visible(oct1, date(2027, 2, 1), 242))
        self.assertFalse(fetch.holiday_visible(oct1, date(2027, 10, 8), 242))  # 已结束

    def test_windows(self):
        deps, rets = fetch.holiday_windows(GW, TODAY)
        self.assertEqual([d.isoformat() for d in deps],
                         ["2027-04-28", "2027-04-29", "2027-04-30", "2027-05-01"])
        self.assertEqual([d.isoformat() for d in rets], ["2027-05-04", "2027-05-05", "2027-05-06"])
        deps, _ = fetch.holiday_windows(GW, date(2027, 4, 29))   # 过去的去程日去掉
        self.assertEqual(deps[0], date(2027, 4, 30))

    def test_leave_days(self):
        # 4/28(三) 4/29(祝) 4/30(五) 5/1-5/5 休 5/6(四) → 4/28、4/30、5/6 = 3 天
        self.assertEqual(fetch.leave_days(date(2027, 4, 28), date(2027, 5, 6), GW, JP_OFF), 3)
        self.assertEqual(fetch.leave_days(date(2027, 5, 1), date(2027, 5, 5), GW, JP_OFF), 0)

    def test_cny_windows(self):
        # 除夕 2/5(五)：去程 1/30(六)〜2/2(二)，返程 2/13(六)、2/14(日)、2/15(一)
        self.assertEqual(fetch.holiday_span(CNY), (date(2027, 1, 30), date(2027, 2, 14)))
        deps, rets = fetch.holiday_windows(CNY, TODAY)
        self.assertEqual([d.isoformat() for d in deps],
                         ["2027-01-30", "2027-01-31", "2027-02-01", "2027-02-02"])
        self.assertEqual([d.isoformat() for d in rets], ["2027-02-13", "2027-02-14", "2027-02-15"])

    def test_cny_eve_on_monday(self):
        # 除夕在周一：前一周周六〜除夕前 3 天的区间颠倒 → 取 除夕前 4 天〜周六
        deps, _ = fetch.holiday_windows(dict(CNY, eve="2028-01-24"), TODAY)
        self.assertEqual((deps[0], deps[-1]), (date(2028, 1, 20), date(2028, 1, 22)))

    def test_cny_leave(self):
        # 1/30→2/14：2/1-2/5 共 5 天 + 2/8-2/12 去掉 2/11 共 4 天 = 9 天
        o = {"d1": "2027-01-30", "d2": "2027-02-14"}
        self.assertEqual(fetch.holiday_match(o, CNY, TODAY, JP_OFF), 9)
        self.assertIsNone(fetch.holiday_match(o, dict(CNY, leave_max_days=8), TODAY, JP_OFF))
        self.assertIsNone(fetch.holiday_match({"d1": "2027-02-05", "d2": "2027-02-14"}, CNY, TODAY, JP_OFF))

    def test_newyear_two_days_leave(self):
        # 12/26(六) 出发 1/3(日) 回来：只请 12/28、12/29
        o = {"d1": "2026-12-26", "d2": "2027-01-03"}
        self.assertEqual(fetch.holiday_match(o, NEWYEAR, TODAY, JP_OFF), 2)

    def test_targets(self):
        cfg = {"fixed": [{"code": "HKG"}], "regions": [{"probe": ["TPE", "HKG"]}]}
        self.assertEqual(fetch.holiday_targets(GW, cfg), ["HKG", "TPE"])
        self.assertEqual(fetch.holiday_targets(CNY, cfg), ["DLC"])


class CardTest(unittest.TestCase):
    def card(self, offers, months):
        s = fetch.summarize(offers, months)["TPE"]
        return {"name": "台北", "code": "TPE", "discovered": False,
                "best": s["best"], "by_month": s["by_month"]}

    def test_month_switch(self):
        jan = fetch.normalize(item(price=30000), TODAY)
        feb = fetch.normalize(item(price=50000, departure_at="2027-02-10", return_at="2027-02-17"), TODAY)
        h = fetch.card_html(self.card([jan, feb], ["2027-01", "2027-02"]), ["2027-01", "2027-02"], {})
        self.assertIn('<div class="opt" data-m="2027-01">', h)          # 最低价月默认显示
        self.assertIn('<div class="opt" data-m="2027-02" hidden>', h)
        self.assertIn('class="chip low on" data-m="2027-01"', h)
        self.assertIn('class="chip" data-m="2027-02" data-p="¥50,000"', h)
        self.assertIn("ddate=2027-02-10", h)                             # 2 月的 Trip.com 链接

    def test_best_outside_months(self):
        jul = fetch.normalize(item(price=20000, departure_at="2027-07-01", return_at="2027-07-08"), TODAY)
        jan = fetch.normalize(item(price=30000), TODAY)
        h = fetch.card_html(self.card([jul, jan], ["2027-01"]), ["2027-01"], {})
        self.assertIn('<div class="opt" data-m="2027-07">', h)
        self.assertIn('<div class="opt" data-m="2027-01" hidden>', h)
        self.assertNotIn(" on", h.split('class="chips"')[1].split("</div>")[0])


class RenderTest(unittest.TestCase):
    def test_mock_page(self):
        import tempfile, os
        with tempfile.TemporaryDirectory() as d:
            out = os.path.join(d, "index.html")
            self.assertEqual(fetch.main(["--mock", "--out", out]), 0)
            with open(out, encoding="utf-8") as f:
                text = f.read()
        for word in ("大连", "沈阳", "香港", "新发现", "暂无缓存价", "最低价排行",
                     "元旦（年末年始）", "除夕 2/5(五)", "五一（GW）", "需请假"):
            self.assertIn(word, text)
        self.assertIn("仅直飞", text)
        self.assertNotIn("转1次", text)


if __name__ == "__main__":
    unittest.main()
