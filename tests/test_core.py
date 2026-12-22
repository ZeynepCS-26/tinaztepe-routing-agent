"""Birim testleri: python -m unittest discover -s tests -v  (proje kökünden)."""
import os
import sys
import unittest

import networkx as nx

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from core.cost_functions import calculate_car_cost, calculate_edge_cost, calculate_transit_cost
from core.delay_model import DelayMatrix
from core.graph_adapter import corridor_subgraph, nearest_node
from core.mdp_agent import ActionType, RoutingMDPAgent, TinaztepeAction, TinaztepeMDPState


def mock_graph() -> nx.MultiDiGraph:
    g = nx.MultiDiGraph()
    g.add_node("A", x=27.00, y=38.00)
    g.add_node("B", x=27.01, y=38.00)
    g.add_node("T", x=27.02, y=38.00)
    g.add_node("S", x=27.015, y=38.01)
    g.add_edge("A", "B", mode="drive", length_km=4, speed_kph=50, signal_wait_min=1.0, free_min=10.8)
    g.add_edge("B", "T", mode="drive", length_km=6, speed_kph=70, signal_wait_min=0.5, free_min=5.6)
    g.add_edge("A", "S", mode="walk", walk_min=5, free_min=5)
    g.add_edge("S", "T", mode="transit", wait_min=6, in_vehicle_min=25, delay_risk=0.2, free_min=31)
    return g


class CostTests(unittest.TestCase):
    def test_car_cost(self):
        self.assertAlmostEqual(calculate_car_cost(3, 50, 1.8, 0.5), 6.98, places=2)

    def test_car_multiplier_clamped(self):
        self.assertAlmostEqual(calculate_car_cost(5, 60, 9.0), calculate_car_cost(5, 60, 2.5))

    def test_transit_cost_with_transfer(self):
        self.assertAlmostEqual(calculate_transit_cost(4, 6, 20, 1.5, True), 38.0)

    def test_edge_cost_dispatch(self):
        self.assertAlmostEqual(calculate_edge_cost({"mode": "walk", "walk_min": 7}), 7.0)
        with self.assertRaises(ValueError):
            calculate_edge_cost({"mode": "uçak"})

    def test_invalid_speed(self):
        with self.assertRaises(ValueError):
            calculate_car_cost(1, 0)


class AgentTests(unittest.TestCase):
    def setUp(self):
        self.agent = RoutingMDPAgent(mock_graph(), "T")

    def test_actions_by_mode(self):
        car = self.agent.get_actions(TinaztepeMDPState("A", 480, "car"))
        bus = self.agent.get_actions(TinaztepeMDPState("A", 480, "transit"))
        self.assertEqual([a.target for a in car], ["B"])
        self.assertEqual([a.target for a in bus], ["S"])

    def test_transition_probabilities_sum_to_one(self):
        s = TinaztepeMDPState("A", 480, "car")
        a = self.agent.get_actions(s)[0]
        total = sum(p for _, p, _ in self.agent.get_transition_states_and_probs(s, a))
        self.assertAlmostEqual(total, 1.0)

    def test_peak_slower_than_offpeak(self):
        vals = {}
        for h in (3, 8):
            s = TinaztepeMDPState("A", h * 60, "car")
            self.agent.values.clear()
            self.agent.value_iteration(s)
            vals[h] = self.agent.compute_value(s)[0]
        self.assertGreater(vals[8], vals[3])

    def test_dead_end_is_infinite(self):
        g = mock_graph()
        g.add_edge("A", "X", mode="drive", length_km=1, speed_kph=50)
        agent = RoutingMDPAgent(g, "T")
        v, _ = agent.compute_value(TinaztepeMDPState("X", 480, "car"))
        self.assertEqual(v, float("inf"))


class AdapterTests(unittest.TestCase):
    def test_nearest_node(self):
        self.assertEqual(nearest_node(mock_graph(), 38.0, 27.019), "T")

    def test_corridor_keeps_path(self):
        sub = corridor_subgraph(mock_graph(), "A", "T")
        self.assertTrue({"A", "B", "T"} <= set(sub.nodes))

    def test_delay_matrix_range(self):
        m = DelayMatrix()
        self.assertTrue(1.0 <= m.traffic_multiplier(480, {}) <= 2.5)
        self.assertLess(m.traffic_multiplier(180, {}), m.traffic_multiplier(480, {}))

    def test_izum_artery_and_live_overlay(self):
        from core.graph_adapter import normalize_road_key
        from core.live_traffic import TrafficOverlay, load_snapshot, save_snapshot, snapshot_path
        from core.planner import RouteResult
        import json
        m = DelayMatrix(day_type="weekday")
        # Yeşildere Caddesi (3928 İZUM kaza kaydı) ara sokağa göre daha yüksek olay/ağır trafik riski almalı
        yesildere = {"highway": "primary", "name": "Yeşildere Caddesi",
                     "road_key": normalize_road_key("Yeşildere Caddesi")}
        quiet = {"highway": "residential", "name": "1234. Sokak", "road_key": "1234"}
        m_yes = m.traffic_multiplier(8 * 60, yesildere)
        m_qui = m.traffic_multiplier(8 * 60, quiet)
        self.assertGreater(m_yes, m_qui)
        self.assertGreater(
            m.heavy_traffic_probability(8 * 60, yesildere, m_yes),
            m.heavy_traffic_probability(8 * 60, quiet, m_qui),
        )
        # Canlı TrafficOverlay mekansal eşleşme önceliği
        ov = TrafficOverlay([(38.3965, 27.1445, 2.35, 0.78)], provider="TestLive")
        m_live = DelayMatrix(day_type="weekday", live_overlay=ov)
        edge_near = {"mid_lat": 38.3966, "mid_lon": 27.1446, "highway": "residential"}
        self.assertAlmostEqual(m_live.traffic_multiplier(3 * 60, edge_near), 2.35, places=2)
        self.assertAlmostEqual(m_live.heavy_traffic_probability(3 * 60, edge_near, 2.35), 0.78, places=2)

        # İşaretli iyileşme oranı: MDP yavaşsa negatif görünmeli (0'a kırpılmamalı)
        r_neg = RouteResult("car", 8, "weekday", "clear", "Hukuk", "hukuk", 21.0, 10.0, 20.0)
        self.assertAlmostEqual(r_neg.improvement_pct, -5.0, places=2)
        r_pos = RouteResult("car", 8, "weekday", "clear", "Hukuk", "hukuk", 18.0, 10.0, 20.0)
        self.assertAlmostEqual(r_pos.improvement_pct, 10.0, places=2)

        # Snapshot yaş kontrolü: 30 dk'dan eski snapshot 'historical', taze olan 'live' olmalı
        p = save_snapshot([(38.4, 27.14, 1.8, 0.5)], "weekend", 4, "TestAPI")
        try:
            fresh = load_snapshot("weekend", 4)
            self.assertIsNotNone(fresh)
            self.assertEqual(fresh.tier, "live")
            with open(p, encoding="utf-8") as f:
                data = json.load(f)
            data["captured_at"] = "2025-01-01T04:00:00"
            with open(p, "w", encoding="utf-8") as f:
                json.dump(data, f)
            stale = load_snapshot("weekend", 4)
            self.assertIsNotNone(stale)
            self.assertEqual(stale.tier, "historical")
            self.assertIn("Tarihsel Snapshot", stale.provider)
        finally:
            if os.path.exists(p):
                os.remove(p)

    def test_gates_and_closed_zone(self):
        from core.campus import ACTIVE_GATES, CLOSED_GATES, in_closed_gate_zone, resolve_gates
        from core.graph_adapter import _is_closed_edge
        # Aktif iki kapı ve kapalı Batı Kapısı (OSM + GTFS ile doğrulanmış konumlar)
        self.assertEqual(set(ACTIVE_GATES), {"hukuk", "ust"})
        self.assertEqual(set(CLOSED_GATES), {"bati"})
        self.assertTrue(_is_closed_edge(38.37585, 27.19360))     # Batı Kapısı
        self.assertFalse(_is_closed_edge(38.37262, 27.19635))    # Hukuk kapısı AÇIK
        self.assertFalse(_is_closed_edge(38.36912, 27.21447))    # Üst kapı AÇIK
        self.assertTrue(in_closed_gate_zone(38.376, 27.1938))    # 'Tınaztepe' durağı (hat 412)
        self.assertEqual(resolve_gates("auto"), ["hukuk", "ust"])
        self.assertEqual(resolve_gates("dogu"), ["hukuk"])       # eski takma ad
        with self.assertRaises(ValueError):
            resolve_gates("bati")

    def test_compact_graph_roundtrip(self):
        import tempfile
        from core.graph_adapter import load_drive_graph, save_compact_graph
        g = mock_graph()
        for _, _, d in g.edges(data=True):
            d.setdefault("signal_wait_min", 0.0)
            d.setdefault("highway", "primary")
            d.setdefault("lanes", 2)
            d.setdefault("name", "Test Cd")
            d.setdefault("geometry", "")
        with tempfile.TemporaryDirectory() as td:
            p = os.path.join(td, "test.compact.json.gz")
            save_compact_graph(g, p)
            g2 = load_drive_graph(p)
            self.assertEqual(set(g2.nodes), set(g.nodes))
            self.assertGreaterEqual(g2.number_of_edges(), 2)

    def test_eshot_in_vehicle_traffic_scaled(self):
        """ESHOT araç içi süresi m(t)/ortalama_m ile ölçeklenir; raylı hatlar etkilenmez."""
        g = nx.MultiDiGraph()
        g.add_edge("B1", "B2", mode="transit", line="ESHOT 304",
                   walk_min=0.0, wait_min=0.0, in_vehicle_min=10.0, delay_risk=0.0)
        g.add_edge("M1", "M2", mode="transit", line="Metro M1",
                   walk_min=0.0, wait_min=0.0, in_vehicle_min=10.0, delay_risk=0.0)
        g.add_edge("S1", "B1", mode="transit", line="ESHOT 304",
                   walk_min=0.0, wait_min=6.0, in_vehicle_min=0.0, delay_risk=0.2)

        def hourly_traffic(t_min: float, _edge: dict) -> float:
            h = int(t_min // 60) % 24
            if h in (7, 8, 9, 17, 18, 19):
                return 1.8
            if 10 <= h <= 16:
                return 1.3
            return 1.0  # 24h ortalama = (6*1.8 + 7*1.3 + 11*1.0)/24 = 1.2875

        agent = RoutingMDPAgent(
            g, goal_node="B2",
            traffic_fn=hourly_traffic,
            delay_fn=lambda _t, _e: 0.2,
            heavy_prob_fn=lambda _t, _e, m: min(0.88, max(0.05, (m - 1.0) / 1.5)),
        )
        act_eshot = TinaztepeAction(ActionType.BOARD, "B2", 0)
        act_metro = TinaztepeAction(ActionType.BOARD, "M2", 0)
        act_board = TinaztepeAction(ActionType.BOARD, "B1", 0)

        def exp_cost(node, t_min, act):
            outs = agent.get_transition_states_and_probs(
                TinaztepeMDPState(node, t_min, "transit"), act
            )
            self.assertAlmostEqual(sum(p for _, p, _ in outs), 1.0, places=6)
            return sum(p * c for _, p, c in outs)

        peak = exp_cost("B1", 8 * 60.0, act_eshot)
        mid = exp_cost("B1", 13 * 60.0, act_eshot)
        night = exp_cost("B1", 3 * 60.0, act_eshot)

        self.assertGreater(peak, 11.5)                  # zirve saatte GTFS'ten belirgin yavaş
        self.assertAlmostEqual(mid, 10.0, delta=0.8)    # ortalama saatte GTFS'e yakın (~10 dk)
        self.assertLess(night, 9.0)                     # gece MIN_TRAFFIC_MULT kırpmasıyla 1.0'a sabitlenmez

        # Raylı sistem (Metro) araç içi süresi karayolu trafiğinden etkilenmez
        self.assertAlmostEqual(exp_cost("M1", 8 * 60.0, act_metro), 10.0, places=5)
        self.assertAlmostEqual(exp_cost("M1", 3 * 60.0, act_metro), 10.0, places=5)

        # Biniş kenarı (in_vehicle_min=0, wait_min=6) rötar dalını kullanır: 0.8*6 + 0.2*(6*2.5) = 7.8
        self.assertAlmostEqual(exp_cost("S1", 8 * 60.0, act_board), 7.8, places=5)

    def test_independent_dijkstra_gate_selection(self):
        """MDP ve klasik Dijkstra kendi kapılarını bağımsız seçebilmeli."""
        from core.planner import RouteResult, _merge_independent_dijkstra
        r_hukuk = RouteResult(
            mode="car", hour=8, day_type="weekday", weather="clear",
            entry_gate="Hukuk Kapısı", gate_key="hukuk",
            expected_min=28.0, free_flow_min=15.0, baseline_expected_min=31.0,
            coords=[(38.3, 27.1)], baseline_coords=[(38.31, 27.11)],
            steps=["Klasik Dijkstra rotası bu saatte: 31.0 dk | MDP önerisi: 28.0 dk"],
        )
        r_ust = RouteResult(
            mode="car", hour=8, day_type="weekday", weather="clear",
            entry_gate="Üst Giriş", gate_key="ust",
            expected_min=24.0, free_flow_min=17.0, baseline_expected_min=26.0,
            coords=[(38.4, 27.2)], baseline_coords=[(38.41, 27.21)],
            steps=["Klasik Dijkstra rotası bu saatte: 26.0 dk | MDP önerisi: 24.0 dk"],
        )
        merged = _merge_independent_dijkstra([r_hukuk, r_ust])
        self.assertEqual(merged.gate_key, "ust")
        self.assertAlmostEqual(merged.expected_min, 24.0)
        self.assertAlmostEqual(merged.free_flow_min, 15.0)
        self.assertAlmostEqual(merged.baseline_expected_min, 31.0)
        self.assertEqual(merged.baseline_coords, [(38.31, 27.11)])
        self.assertIn("Hukuk Kapısı", merged.steps[-1])

    def test_attach_point_connects_all_stops_within_radius(self):
        """attach_point, radius_m içinde 10'dan fazla durak olsa da hepsini bağlar (başlangıç ve hedef)."""
        from core.transit_graph import attach_point
        g = nx.MultiDiGraph()
        stops = []
        # 25 durak, tamamı ~50-700 m içinde; 1 durak ~2000 m dışarıda
        for i in range(25):
            sid = ("S", "eshot", f"D{i}")
            g.add_node(sid, lat=38.4660 + i * 0.00025, lon=27.2150, name=f"Durak {i}", kind="stop")
            stops.append(sid)
        far = ("S", "eshot", "FAR")
        g.add_node(far, lat=38.4860, lon=27.2150, name="Uzak Durak", kind="stop")
        stops.append(far)
        g.graph["stops"] = stops
        g.graph["onboard_at"] = {}

        g_orig = g.copy()
        orig = attach_point(g_orig, 38.4660, 27.2150, goal=False, radius_m=900.0)
        connected_orig = set(g_orig.successors(orig))
        self.assertEqual(len(connected_orig), 25)
        self.assertNotIn(far, connected_orig)

        g_goal = g.copy()
        goal = attach_point(g_goal, 38.4660, 27.2150, goal=True, radius_m=900.0, strict=True)
        connected_goal = set(g_goal.predecessors(goal))
        self.assertEqual(len(connected_goal), 25)
        self.assertNotIn(far, connected_goal)

    def test_eshot_weather_monotonic_and_night_floor(self):
        """18:00'de ESHOT süresi açık < yağmur < fırtına olmalı; gece 0,85 altına düşmemeli."""
        g = nx.MultiDiGraph()
        g.add_edge("B1", "B2", mode="transit", line="ESHOT 304",
                   walk_min=0.0, wait_min=0.0, in_vehicle_min=10.0, delay_risk=0.0)
        act = TinaztepeAction(ActionType.BOARD, "B2", 0)

        def eshot_exp(weather: str, hour: float) -> float:
            dm = DelayMatrix(day_type="weekday", weather=weather, live_overlay=None)
            t_fn, d_fn, h_fn = dm.agent_functions_full()
            ag = RoutingMDPAgent(g, goal_node="B2", traffic_fn=t_fn, delay_fn=d_fn, heavy_prob_fn=h_fn)
            outs = ag.get_transition_states_and_probs(TinaztepeMDPState("B1", hour * 60.0, "transit"), act)
            return sum(p * c for _, p, c in outs)

        c_clear = eshot_exp("clear", 18.0)
        c_rain = eshot_exp("rain", 18.0)
        c_storm = eshot_exp("storm", 18.0)
        self.assertLess(c_clear, c_rain)
        self.assertLess(c_rain, c_storm)

        c_night = eshot_exp("clear", 3.0)
        self.assertGreaterEqual(c_night, 8.5)  # 0.85 alt sınır (0.63 gibi aşırı hızlanma yok)
        self.assertLess(c_night, 10.0)

    def test_distributional_evaluator_handles_hour_cliff(self):
        """_evaluate_edges saat sınırında ortalama-saat (Jensen) sapması üretmeden tam beklentiyi hesaplar."""
        from core.planner import _evaluate_edges
        g = nx.MultiDiGraph()
        # 1. adım: 18:50'de biniş (p=0.8 -> 5 dk => 18:55; p=0.2 -> 12.5 dk => 19:02.5)
        g.add_edge("S", "B1", mode="transit", line="İZBAN", walk_min=0.0, wait_min=5.0,
                   in_vehicle_min=0.0, delay_risk=0.2)
        # 2. adım: 18:xx'te 20 dk, 19:xx'te 10 dk süren kenar
        g.add_edge("B1", "B2", mode="transit", line="ESHOT 390", walk_min=0.0, wait_min=0.0,
                   in_vehicle_min=10.0, delay_risk=0.0)

        def step_traffic(t_min: float, _e: dict) -> float:
            return 2.0 if int(t_min // 60) % 24 == 18 else 1.0

        ag = RoutingMDPAgent(
            g, goal_node="B2",
            traffic_fn=step_traffic,
            delay_fn=lambda _t, _e: 0.2,
            heavy_prob_fn=lambda _t, _e, _m: 0.5,
        )
        # 18:50 başlangıç: %80 olasılıkla 18:55'te (h=18), %20 olasılıkla 19:03'te (h=19) 2. kenara girer
        ev = _evaluate_edges(ag, g, [("S", "B1", 0), ("B1", "B2", 0)], 18 * 60 + 50, "transit")
        c18 = sum(p * c for _, p, c in ag.get_transition_states_and_probs(
            TinaztepeMDPState("B1", 18 * 60 + 55, "transit"), TinaztepeAction(ActionType.BOARD, "B2", 0)))
        c19 = sum(p * c for _, p, c in ag.get_transition_states_and_probs(
            TinaztepeMDPState("B1", 19 * 60 + 3, "transit"), TinaztepeAction(ActionType.BOARD, "B2", 0)))
        expected_exact = (0.8 * 5.0 + 0.2 * 12.5) + (0.8 * c18 + 0.2 * c19)
        self.assertAlmostEqual(ev, expected_exact, places=4)


class GtfsGateTests(unittest.TestCase):
    """Gerçek ESHOT GTFS verisi varsa: hangi hat hangi kapıya giriyor tutarlı mı?"""

    GTFS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                        "data", "gtfs_izmir", "eshot", "stop_times.txt")

    @unittest.skipUnless(os.path.exists(GTFS), "GTFS verisi indirilmemiş (scripts/download_gtfs.py)")
    def test_gate_line_attribution(self):
        from core.campus import ACTIVE_GATES
        from core.planner import GTFS_ROOT
        from core.transit_graph import attach_point, build_transit_graph, load_patterns
        g = build_transit_graph(load_patterns(GTFS_ROOT, "weekday"), 8)
        lines = {}
        for key, gate in ACTIVE_GATES.items():
            gg = g.copy()
            goal = attach_point(gg, gate.lat, gate.lon, goal=True, k=12,
                                radius_m=gate.attach_radius_m, strict=True)
            into = set()
            for u, _, d in gg.in_edges(goal, data=True):
                if gg.nodes[u].get("kind") == "onboard":
                    into.add(str(gg.nodes[u].get("line")))
            stops = {gg.nodes[u].get("name") for u, _ in gg.in_edges(goal)}
            lines[key] = (into, stops)
        ust_lines = " ".join(lines["ust"][0])
        for ln in ("290", "390", "690"):
            self.assertIn(ln, ust_lines)
        self.assertNotIn("171", ust_lines)                       # 171 üstten girmez
        self.assertTrue(lines["ust"][1] <= {"Kampüs Çıkış"})     # üst kapıya sadece 'Kampüs Çıkış'
        hukuk_lines = " ".join(lines["hukuk"][0])
        self.assertIn("171", hukuk_lines)
        for ln in ("290", "390", "690", "412"):                  # 90'lılar üstten, 412 Batı (kapalı)
            self.assertNotIn(ln, hukuk_lines.split())


if __name__ == "__main__":
    unittest.main()
