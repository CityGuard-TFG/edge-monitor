import time
import unittest

from app.gps_client import (
    _apply_sky,
    _apply_tpv,
    _compile_satellites_summary,
    _lock,
    _sat_cache,
    _state,
    _used_by_gnss,
    classify_gnss,
    get_gps,
    parse_gsa_sentence,
    parse_gsv_sentence,
)


class TestGpsClient(unittest.TestCase):
    def setUp(self):
        _sat_cache.clear()
        _used_by_gnss.clear()
        _state["fix"] = "none"
        _state["satellites"] = []
        _state["satellites_visible"] = None
        _state["satellites_used"] = None
        _state["constellations"] = {
            "GPS": 0,
            "GLONASS": 0,
            "BeiDou": 0,
            "Galileo": 0,
        }
        _state["avg_snr_db"] = None
        _state["signal_quality"] = "none"
        for dop in ("hdop", "vdop", "pdop", "gdop", "tdop"):
            _state[dop] = None

    def test_classify_gnss(self):
        self.assertEqual(classify_gnss(1), "GPS")
        self.assertEqual(classify_gnss(32), "GPS")
        self.assertEqual(classify_gnss(70), "GLONASS")
        self.assertEqual(classify_gnss(86), "GLONASS")
        self.assertEqual(classify_gnss(210), "BeiDou")
        self.assertEqual(classify_gnss(310), "Galileo")
        self.assertEqual(classify_gnss(40, prefix="GP"), "GPS")
        self.assertEqual(classify_gnss(70, prefix="GL"), "GLONASS")
        self.assertEqual(classify_gnss(22, prefix="BD"), "BeiDou")
        self.assertEqual(classify_gnss(22, prefix="GB"), "BeiDou")
        self.assertEqual(classify_gnss(12, prefix="GA"), "Galileo")
        self.assertEqual(classify_gnss(1, prefix="GQ"), "QZSS")
        self.assertEqual(classify_gnss(1, prefix="QZ"), "QZSS")

    def test_parse_gsv_sentence(self):
        now = time.time()
        # GLONASS with 3 satellites
        glgsv = "$GLGSV,1,1,03,78,,,37,70,,,41,86,,,32,0*7C"
        parse_gsv_sentence(glgsv, now=now)

        # GPS with 2 satellites
        gpgsv = "$GPGSV,1,1,02,15,45,120,28,24,30,210,22,0*64"
        parse_gsv_sentence(gpgsv, now=now)

        _compile_satellites_summary(now=now)

        self.assertEqual(_state["satellites_visible"], 5)
        self.assertEqual(_state["constellations"]["GLONASS"], 3)
        self.assertEqual(_state["constellations"]["GPS"], 2)
        self.assertIsNotNone(_state["avg_snr_db"])
        self.assertIn(_state["signal_quality"], ("good", "moderate", "weak"))

        # Verify PRN 15 parsed elevation and azimuth
        sat_15 = next(s for s in _state["satellites"] if s["prn"] == 15)
        self.assertEqual(sat_15["elevation"], 45)
        self.assertEqual(sat_15["azimuth"], 120)
        self.assertEqual(sat_15["snr"], 28.0)

    def test_parse_gsa_sentence_marks_used(self):
        now = time.time()
        parse_gsv_sentence("$GLGSV,1,1,03,78,,,37,70,,,41,86,,,32,0*7C", now=now)
        parse_gsa_sentence("$GNGSA,A,3,70,78,86,,,,,,,,,,1.8,1.2,1.4,2*02")
        _compile_satellites_summary(now=now)

        self.assertEqual(_state["fix"], "3d")
        self.assertEqual(_state["hdop"], 1.2)
        self.assertEqual(_state["pdop"], 1.8)
        self.assertEqual(_state["vdop"], 1.4)
        self.assertEqual(_state["satellites_used"], 3)

    def test_multiconstellation_shared_prn_and_used_flags(self):
        now = time.time()
        sample_lines = [
            "$GNGSA,A,3,02,07,08,10,16,26,27,32,,,,,1.7,1.2,1.2,1*3C",
            "$GNGSA,A,3,22,26,,,,,,,,,,,1.7,1.2,1.2,4*36",
            "$GNGSA,A,3,79,,,,,,,,,,,,1.7,1.2,1.2,2*3A",
            "$GPGSV,3,1,10,01,13,248,,02,36,263,16,07,08,291,16,08,54,310,19,0*6D",
            "$GPGSV,3,2,10,10,20,100,25,16,30,150,28,22,40,200,24,26,50,250,30,0*60",
            "$BDGSV,1,1,02,22,21,149,33,26,27,217,35,0*7A",
            "$GLGSV,2,1,06,78,05,183,38,66,27,107,,82,41,289,33,80,43,302,,0*76",
        ]
        with _lock:
            for line in sample_lines:
                if line.split(",", 1)[0].endswith("GSA"):
                    parse_gsa_sentence(line)
                else:
                    parse_gsv_sentence(line, now=now)
            _compile_satellites_summary(now=now)

        snapshot = get_gps()
        by_key = {(s["gnss"], s["prn"]): s for s in snapshot["satellites"]}

        # GPS 22 and BeiDou 22 are both present, and GPS 26 and BeiDou 26 are both present.
        self.assertIn(("GPS", 22), by_key)
        self.assertIn(("BeiDou", 22), by_key)
        self.assertIn(("GPS", 26), by_key)
        self.assertIn(("BeiDou", 26), by_key)

        # Used flags are tracked independently per system.
        self.assertFalse(by_key[("GPS", 22)]["used"])
        self.assertTrue(by_key[("BeiDou", 22)]["used"])
        self.assertTrue(by_key[("GPS", 26)]["used"])
        self.assertTrue(by_key[("BeiDou", 26)]["used"])
        self.assertFalse(by_key[("GPS", 1)]["used"])
        self.assertTrue(by_key[("GPS", 2)]["used"])
        self.assertTrue(by_key[("GPS", 7)]["used"])
        self.assertTrue(by_key[("GPS", 8)]["used"])
        self.assertTrue(by_key[("GPS", 10)]["used"])
        self.assertTrue(by_key[("GPS", 16)]["used"])
        for gl_prn in (78, 66, 82, 80):
            self.assertFalse(by_key[("GLONASS", gl_prn)]["used"])

        self.assertEqual(snapshot["satellites_visible"], 14)
        self.assertEqual(snapshot["satellites_used"], 8)
        self.assertEqual(snapshot["constellations"]["GPS"], 8)
        self.assertEqual(snapshot["constellations"]["BeiDou"], 2)
        self.assertEqual(snapshot["constellations"]["GLONASS"], 4)

        expected_keys = {"prn", "gnss", "elevation", "azimuth", "snr", "used"}
        for sat in snapshot["satellites"]:
            self.assertEqual(set(sat.keys()), expected_keys)

    def test_gsa_replaces_used_set_when_prn_omitted(self):
        now = time.time()
        with _lock:
            parse_gsv_sentence(
                "$GPGSV,1,1,02,22,40,200,24,26,50,250,30,0*60", now=now
            )
            parse_gsv_sentence(
                "$BDGSV,1,1,02,22,21,149,33,26,27,217,35,0*7A", now=now
            )
            parse_gsa_sentence(
                "$GNGSA,A,3,02,07,08,10,16,26,27,32,,,,,1.7,1.2,1.2,1*3C"
            )
            parse_gsa_sentence(
                "$GNGSA,A,3,22,26,,,,,,,,,,,1.7,1.2,1.2,4*36"
            )
            _compile_satellites_summary(now=now)

        by_key = {(s["gnss"], s["prn"]): s for s in _state["satellites"]}
        self.assertTrue(by_key[("BeiDou", 22)]["used"])
        self.assertTrue(by_key[("BeiDou", 26)]["used"])
        self.assertTrue(by_key[("GPS", 26)]["used"])
        self.assertFalse(by_key[("GPS", 22)]["used"])

        # Later BeiDou GSA omits PRN 22: only BeiDou 22 is cleared; GPS 26 stays used.
        with _lock:
            parse_gsa_sentence(
                "$GNGSA,A,3,26,,,,,,,,,,,,1.7,1.2,1.2,4*34"
            )
            _compile_satellites_summary(now=now)

        by_key = {(s["gnss"], s["prn"]): s for s in _state["satellites"]}
        self.assertFalse(by_key[("BeiDou", 22)]["used"])
        self.assertTrue(by_key[("BeiDou", 26)]["used"])
        self.assertTrue(by_key[("GPS", 26)]["used"])
        self.assertEqual(_state["satellites_used"], 2)

        # Later GPS GSA omits all PRNs: GPS 26 is cleared; BeiDou 26 stays used.
        with _lock:
            parse_gsa_sentence(
                "$GNGSA,A,3,,,,,,,,,,,,,1.7,1.2,1.2,1*30"
            )
            _compile_satellites_summary(now=now)

        by_key = {(s["gnss"], s["prn"]): s for s in _state["satellites"]}
        self.assertFalse(by_key[("GPS", 26)]["used"])
        self.assertTrue(by_key[("BeiDou", 26)]["used"])
        self.assertEqual(_state["satellites_used"], 1)

    def test_gsa_system_id_talker_and_gn_fallbacks(self):
        now = time.time()
        with _lock:
            parse_gsv_sentence(
                "$GPGSV,1,1,02,02,36,263,16,22,40,200,24,0*60", now=now
            )
            parse_gsv_sentence(
                "$BDGSV,1,1,01,22,21,149,33,0*7A", now=now
            )
            parse_gsv_sentence(
                "$GAGSV,1,1,01,05,45,180,31,0*50", now=now
            )
            parse_gsv_sentence(
                "$GQGSV,1,1,01,03,60,120,29,0*50", now=now
            )
            parse_gsv_sentence(
                "$GLGSV,1,1,01,78,05,183,38,0*76", now=now
            )

            # System IDs 3 (Galileo) and 5 (QZSS)
            parse_gsa_sentence("$GNGSA,A,3,05,,,,,,,,,,,,1.5,1.0,1.1,3*00")
            parse_gsa_sentence("$GNGSA,A,3,03,,,,,,,,,,,,1.5,1.0,1.1,5*00")

            # No system ID: talker BD selects BeiDou without affecting GPS 22
            parse_gsa_sentence("$BDGSA,A,3,22,,,,,,,,,,,,1.5,1.0,1.1*00")

            # No system ID and GN talker: falls back to PRN ranges (2 -> GPS, 78 -> GLONASS)
            parse_gsa_sentence("$GNGSA,A,3,02,78,,,,,,,,,,,1.5,1.0,1.1*00")
            _compile_satellites_summary(now=now)

        by_key = {(s["gnss"], s["prn"]): s for s in _state["satellites"]}
        self.assertTrue(by_key[("Galileo", 5)]["used"])
        self.assertTrue(by_key[("QZSS", 3)]["used"])
        self.assertTrue(by_key[("BeiDou", 22)]["used"])
        self.assertFalse(by_key[("GPS", 22)]["used"])
        self.assertTrue(by_key[("GPS", 2)]["used"])
        self.assertTrue(by_key[("GLONASS", 78)]["used"])

    def test_apply_sky_updates_dops_without_adding_satellites(self):
        now = time.time()
        with _lock:
            parse_gsv_sentence(
                "$BDGSV,1,1,02,22,21,149,33,26,27,217,35,0*7A", now=now
            )
            _compile_satellites_summary(now=now)

        _apply_sky({
            "class": "SKY",
            "hdop": 1.15,
            "vdop": 1.45,
            "pdop": 1.85,
            "gdop": 2.05,
            "tdop": 0.95,
            "satellites": [
                {"PRN": 422, "gnssid": 3, "svid": 22, "el": 21, "az": 149, "ss": 33, "used": True},
                {"PRN": 15, "gnssid": 0, "svid": 15, "el": 45, "az": 120, "ss": 28, "used": True},
            ],
        })

        self.assertEqual(_state["hdop"], 1.15)
        self.assertEqual(_state["vdop"], 1.45)
        self.assertEqual(_state["pdop"], 1.85)
        self.assertEqual(_state["gdop"], 2.05)
        self.assertEqual(_state["tdop"], 0.95)
        self.assertEqual(_state["satellites_visible"], 2)
        self.assertEqual(
            {(s["gnss"], s["prn"]) for s in _state["satellites"]},
            {("BeiDou", 22), ("BeiDou", 26)},
        )

    def test_apply_sky_on_empty_cache_does_not_add_satellites(self):
        _apply_sky({
            "class": "SKY",
            "hdop": 2.5,
            "satellites": [
                {"PRN": 401, "el": 30, "az": 100, "ss": 35, "used": True},
            ],
        })
        self.assertEqual(_state["hdop"], 2.5)
        self.assertEqual(_state["satellites"], [])
        self.assertEqual(_state["satellites_visible"], 0)
        self.assertEqual(_sat_cache, {})

    def test_apply_tpv(self):
        tpv = {
            "mode": 3,
            "lat": 41.3879,
            "lon": 2.1699,
            "altHAE": 125.4,
            "speed": 12.5,
            "track": 90.0,
            "epx": 3.5,
            "epy": 4.0,
            "epv": 6.2,
            "time": "2026-08-29T19:20:00.000Z",
        }
        _apply_tpv(tpv)

        self.assertEqual(_state["fix"], "3d")
        self.assertEqual(_state["latitude"], 41.3879)
        self.assertEqual(_state["longitude"], 2.1699)
        self.assertEqual(_state["altitude_m"], 125.4)
        self.assertEqual(_state["speed_kmh"], 45.0)
        self.assertEqual(_state["track_deg"], 90.0)
        self.assertEqual(_state["epx"], 3.5)
        self.assertEqual(_state["epy"], 4.0)
        self.assertEqual(_state["epv"], 6.2)


if __name__ == "__main__":
    unittest.main()
