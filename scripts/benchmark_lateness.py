"""Başarı ölçütü: zirve saatlerde klasik Dijkstra'ya göre GEÇ KALMA oranındaki iyileşme (K3 - test).

Ekibin kendi modeli kullanılır, core/ altındaki hiçbir dosya değiştirilmez:
    * Yol ağı, kapılar, koridor alt grafı ve gecikme matrisi core.planner ile aynı şekilde kurulur.
    * Belirsizlik, RoutingMDPAgent.get_transition_states_and_probs() ile tanımlı iki sonuçlu geçişlerdir
      (araba: hafif/ağır trafik, toplu taşıma: zamanında/rötarlı sefer).

Karşılaştırılan iki yöntem, AYNI rastgele senaryolarda (common random numbers) Monte Carlo ile sürülür:
    * Klasik Dijkstra: trafiksiz süreye göre en kısa yol, en yakın (serbest akışta) açık kapıya;
      yola çıkmadan önce sabitlenir.
    * MDP ajanı: açık kapılardan beklenen süresi en küçük olana gider; her adımda o anki gerçek
      saate göre Value Iteration politikasından eylem seçer (uyarlanabilir politika).

Geç kalma: öğrencinin ayırdığı süre (bütçe) aşılırsa geç kalınmıştır. Bütçe her yolculuk için
Dijkstra rotasının o saatteki beklenen süresinin SLACK katıdır (ör. 1.10 = %10 pay).

Senaryolar arası gün düzeyi korelasyon (--corr, varsayılan 0.6): ekibin modelinde her kenar bağımsız
olduğundan yüzlerce kenarın toplamı neredeyse sabit kalır ve geç kalma ölçülemez. Gerçekte kötü trafik
günü tüm yolları birlikte etkiler. Kenar olasılıkları korunur, yalnızca bağımlılık eklenir; --corr 0
ekibin modelini aynen kullanır.

Kullanım:
    python scripts/benchmark_lateness.py                     # varsayılan: araba, 08:00 ve 17:30, 300 senaryo
    python scripts/benchmark_lateness.py --mode transit --samples 200
    python scripts/benchmark_lateness.py --hours 8 13 17.5 --slack 1.0 1.1 1.2 --csv sonuc.csv
"""
from __future__ import annotations

import argparse
import csv
import math
import os
import random
import sys
import time
import zlib
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

import networkx as nx

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from core.campus import ACTIVE_GATES, dist_m  # noqa: E402
from core.delay_model import weather_traffic_factor  # noqa: E402
from core.graph_adapter import corridor_subgraph, load_drive_graph, nearest_node  # noqa: E402
from core.mdp_agent import (TIME_BUCKET_MIN, RoutingMDPAgent, TinaztepeAction,  # noqa: E402
                            TinaztepeMDPState)
from core.planner import GTFS_ROOT, ROAD_PATH, _delay_fns  # noqa: E402
from core.transit_graph import (attach_campus_goal, attach_point,  # noqa: E402
                                build_transit_graph, load_patterns)

# Başlangıç noktaları (ESHOT GTFS durak konumları)
ORIGINS: List[Tuple[str, float, float]] = [
    ("Şirinyer Aktarma", 38.3903, 27.1488),
    ("Buca Belediye", 38.3905, 27.1632),
    ("Buca Kooperatif", 38.3678, 27.1875),
    ("Adatepe", 38.3852, 27.1853),
    ("Evka-1", 38.3990, 27.1979),
    ("Kozağaç", 38.3768, 27.1696),
    ("Göksu", 38.3663, 27.1527),
    ("Kemer Aktarma", 38.4216, 27.1567),
    ("Üçyol Metro", 38.4058, 27.1211),
    ("Konak", 38.4189, 27.1287),
    ("Halkapınar", 38.4330, 27.1693),
    ("Bornova", 38.4660, 27.2150),
    ("Karşıyaka", 38.4592, 27.1100),
    ("Gaziemir", 38.3190, 27.1330),
]
MAX_SNAP_M = 400.0  # Başlangıç noktası yol ağının dışında kalıyorsa yolculuk atlanır


@dataclass
class Problem:
    """Tek bir kapıya giden, Value Iteration'ı çözülmüş MDP + Dijkstra taban çizgileri."""
    gate: str
    graph: nx.MultiDiGraph
    origin: object
    goal: object
    agent: RoutingMDPAgent
    expected_min: float
    free_path: List
    free_min: float
    exp_path: List
    exp_static_min: float


# --------------------------------------------------------------------------- #
# Ortak rastgele sayılar: aynı senaryoda aynı kenar, aynı zaman kovasında aynı şansı görür
# --------------------------------------------------------------------------- #
class Scenario:
    """Bir senaryo = bir gün. Kenar sonuçları ekibin olasılıklarıyla örneklenir.

    corr > 0 ise aynı gündeki kenarlar birlikte iyi/kötü olur (Gauss kopulası): her kenarın
    hafif/ağır olasılığı aynen korunur, yalnızca kenarlar arası bağımlılık eklenir.
    corr = 0 ekibin modelini olduğu gibi (bağımsız kenarlar) kullanır.
    """

    def __init__(self, seed: int, corr: float = 0.0):
        self.seed = seed
        self.corr = corr
        self.z_day = random.Random(seed).gauss(0.0, 1.0)
        self._u: Dict[tuple, float] = {}

    def uniform(self, u, v, k, t_min: float) -> float:
        key = (u, v, k, int(t_min // 15))
        if key not in self._u:
            z_edge = random.Random(zlib.crc32(repr((self.seed,) + key).encode())).gauss(0.0, 1.0)
            # Büyük z = kötü gün; get_transition sonuç sırası [hafif, ağır] olduğundan u büyüdükçe ağır
            z = self.corr * self.z_day + math.sqrt(1.0 - self.corr ** 2) * z_edge
            self._u[key] = 0.5 * (1.0 + math.erf(z / math.sqrt(2.0)))
        return self._u[key]


def _step(agent: RoutingMDPAgent, s: TinaztepeMDPState, a: TinaztepeAction, sc: Scenario) -> float:
    """Eylemi senaryoya göre örnekler; harcanan süreyi (dk) döndürür."""
    outs = agent.get_transition_states_and_probs(s, a)
    x = sc.uniform(s.node, a.target, a.edge_key, s.time_min)
    acc = 0.0
    for _, p, cost in outs:
        acc += p
        if x < acc:
            return cost
    return outs[-1][2]


def _cheapest_key(g: nx.MultiDiGraph, u, v) -> int:
    return min(g[u][v], key=lambda k: g[u][v][k].get("free_min", 1e9))


def _edge_expected_cost(agent: RoutingMDPAgent, u, v, k: int, ed: dict,
                        t_min: float, mode: str) -> float:
    a = TinaztepeAction(agent._action_type_for(ed), v, k)
    outs = agent.get_transition_states_and_probs(TinaztepeMDPState(u, t_min, mode), a)
    return sum(p * c for _, p, c in outs)


def _expected_cost_dijkstra(agent: RoutingMDPAgent, g: nx.MultiDiGraph,
                            origin, goal, t0: float, mode: str) -> Tuple[float, List]:
    """Kalkış saatindeki (t0) beklenen kenar maliyetleriyle statik en kısa yol."""
    allowed = {"drive"} if mode == "car" else {"walk", "transit", "transfer"}

    def _w(u, v, edge_dict):
        best = float("inf")
        for k, ed in edge_dict.items():
            if ed.get("mode", "drive") not in allowed:
                continue
            c = _edge_expected_cost(agent, u, v, k, ed, t0, mode)
            if c < best:
                best = c
        return best

    return nx.single_source_dijkstra(g, origin, goal, weight=_w)


def simulate_fixed(agent: RoutingMDPAgent, g: nx.MultiDiGraph, path: List, t0: float,
                   sc: Scenario, use_exp_key: bool = False) -> float:
    """Önceden sabitlenmiş rotayı (klasik veya beklenen maliyetli Dijkstra) senaryoda sürer."""
    t = t0
    mode = agent_mode(agent)
    for u, v in zip(path, path[1:]):
        if use_exp_key:
            k = min(g[u][v], key=lambda kk: _edge_expected_cost(agent, u, v, kk, g[u][v][kk], t0, mode))
        else:
            k = _cheapest_key(g, u, v)
        a = TinaztepeAction(agent._action_type_for(g[u][v][k]), v, k)
        t += _step(agent, TinaztepeMDPState(u, t, mode), a, sc)
    return t - t0


def agent_mode(agent: RoutingMDPAgent) -> str:
    return getattr(agent, "_bench_mode", "car")


def simulate_policy(p: Problem, t0: float, sc: Scenario, max_steps: int = 4000) -> Tuple[float, bool]:
    """MDP politikasını senaryoda sürer: her adımda gerçek saate göre en iyi eylem.

    Politika bir döngüye girer ya da çıkmaz sokağa düşerse kalan yol trafiksiz en kısa yol ile
    tamamlanır (ikinci değer True döner; raporda 'yedek' sayısı olarak gösterilir).
    """
    agent, mode = p.agent, agent_mode(p.agent)
    s = TinaztepeMDPState(p.origin, t0, mode)
    visited = {p.origin}
    for _ in range(max_steps):
        if agent.is_end(s):
            return s.time_min - t0, False
        b = int(round(s.time_min / TIME_BUCKET_MIN))
        if agent._solved_max_bucket is not None:
            b = min(b, agent._solved_max_bucket)
        _, a = agent.compute_value(TinaztepeMDPState(s.node, float(b * TIME_BUCKET_MIN), mode))
        if a is None or a.target in visited:
            break
        visited.add(a.target)
        s = TinaztepeMDPState(a.target, s.time_min + _step(agent, s, a, sc), mode)
    if agent.is_end(s):
        return s.time_min - t0, False
    rest = nx.shortest_path(p.full_graph, s.node, p.goal, weight="free_min")
    return s.time_min - t0 + simulate_fixed(p.full_agent, p.full_graph, rest, s.time_min, sc), True


# --------------------------------------------------------------------------- #
# Problem kurulumu (core.planner ile aynı adımlar)
# --------------------------------------------------------------------------- #
_road: Optional[nx.MultiDiGraph] = None
_patterns: Dict[str, dict] = {}


def build_car(lat, lon, hour, day_type, weather, gate_key) -> Optional[Problem]:
    global _road
    if _road is None:
        _road = load_drive_graph(ROAD_PATH, skip_closed=True)
    g = _road
    gate = ACTIVE_GATES[gate_key]
    origin = nearest_node(g, lat, lon)
    if dist_m(lat, lon, g.nodes[origin]["y"], g.nodes[origin]["x"]) > MAX_SNAP_M:
        return None
    goal = nearest_node(g, gate.lat, gate.lon)
    try:
        base, free_path = nx.single_source_dijkstra(g, origin, goal, weight="free_min")
    except nx.NetworkXNoPath:
        return None
    sub = corridor_subgraph(g, origin, goal, slack=1.22 if base < 14 else 1.15, extra_min=2.0)
    t_fn, d_fn, h_fn, _ = _delay_fns(day_type, hour, weather)
    agent = RoutingMDPAgent(sub, goal, traffic_fn=t_fn, delay_fn=d_fn, heavy_prob_fn=h_fn,
                            weather_traffic_factor=weather_traffic_factor(weather))
    agent._bench_mode = "car"
    start = TinaztepeMDPState(origin, hour * 60, "car")
    agent.value_iteration(start, horizon_min=max(45.0, base * 3.0))
    exp = agent.compute_value(start)[0]
    # Dijkstra rotası koridorun tamamen içinde olmayabilir: sabit rota tam graf üzerinde sürülür
    full_agent = RoutingMDPAgent(g, goal, traffic_fn=t_fn, delay_fn=d_fn, heavy_prob_fn=h_fn,
                            weather_traffic_factor=weather_traffic_factor(weather))
    full_agent._bench_mode = "car"
    exp_static, exp_path = _expected_cost_dijkstra(full_agent, g, origin, goal, hour * 60, "car")
    p = Problem(gate_key, sub, origin, goal, agent, exp, free_path, base, exp_path, exp_static)
    p.full_graph, p.full_agent = g, full_agent
    return p


def build_transit(lat, lon, hour, day_type, weather, gate_key) -> Optional[Problem]:
    gtfs_day = day_type if day_type in ("weekday", "saturday", "sunday") else "weekday"
    if gtfs_day not in _patterns:
        _patterns[gtfs_day] = load_patterns(GTFS_ROOT, gtfs_day)
    gate = ACTIVE_GATES[gate_key]
    g = build_transit_graph(_patterns[gtfs_day], int(hour))
    origin = attach_point(g, lat, lon, goal=False)
    goal = attach_campus_goal(g, gate.campus_stops, name=gate.arrival_label or gate.label)
    if goal is None:
        goal = attach_point(g, gate.lat, gate.lon, goal=True,
                            radius_m=gate.attach_radius_m, strict=True, name=gate.label)
    try:
        base, free_path = nx.single_source_dijkstra(g, origin, goal, weight="free_min")
    except nx.NetworkXNoPath:
        return None
    sub = corridor_subgraph(g, origin, goal, slack=1.15, extra_min=3.0)
    t_fn, d_fn, h_fn, _ = _delay_fns(day_type, hour, weather)
    agent = RoutingMDPAgent(sub, goal, traffic_fn=t_fn, delay_fn=d_fn, heavy_prob_fn=h_fn,
                            weather_traffic_factor=weather_traffic_factor(weather))
    agent._bench_mode = "transit"
    start = TinaztepeMDPState(origin, hour * 60, "transit")
    agent.value_iteration(start, horizon_min=max(60.0, base * 2.0 + 30.0))
    exp = agent.compute_value(start)[0]
    full_agent = RoutingMDPAgent(g, goal, traffic_fn=t_fn, delay_fn=d_fn, heavy_prob_fn=h_fn,
                            weather_traffic_factor=weather_traffic_factor(weather))
    full_agent._bench_mode = "transit"
    exp_static, exp_path = _expected_cost_dijkstra(full_agent, g, origin, goal, hour * 60, "transit")
    p = Problem(gate_key, sub, origin, goal, agent, exp, free_path, base, exp_path, exp_static)
    p.full_graph, p.full_agent = g, full_agent
    return p


# --------------------------------------------------------------------------- #
def _fmt_pct(x: float) -> str:
    return f"%{100 * x:5.1f}"


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--mode", choices=["car", "transit"], default="car")
    ap.add_argument("--hours", type=float, nargs="+", default=[8.0, 17.5],
                    help="Kalkış saatleri (zirve: 8 ve 17.5)")
    ap.add_argument("--day", default="weekday", choices=["weekday", "saturday", "sunday"])
    ap.add_argument("--weather", default="clear", choices=["clear", "rain", "storm"])
    ap.add_argument("--samples", type=int, default=300, help="Yolculuk başına Monte Carlo senaryosu")
    ap.add_argument("--slack", type=float, nargs="+", default=[1.0, 1.05, 1.10],
                    help="Bütçe = slack x Dijkstra rotasının beklenen süresi")
    ap.add_argument("--corr", type=float, default=0.6,
                    help="Gün içi trafik korelasyonu (0 = ekibin modeli, bağımsız kenarlar)")
    ap.add_argument("--seed", type=int, default=7)
    ap.add_argument("--csv", help="Yolculuk bazında sonuçları CSV'ye yaz")
    args = ap.parse_args()

    build = build_car if args.mode == "car" else build_transit
    rows, skipped = [], []
    t_start = time.time()

    for hour in args.hours:
        for name, lat, lon in ORIGINS:
            probs = [build(lat, lon, hour, args.day, args.weather, k) for k in ACTIVE_GATES]
            probs = [p for p in probs if p is not None]
            if not probs:
                skipped.append(f"{name} {hour:g}")
                continue
            mdp = min(probs, key=lambda p: p.expected_min)      # ajan: beklenen süresi en küçük kapı
            exp_d = min(probs, key=lambda p: p.exp_static_min)  # beklenen maliyetli Dijkstra (statik)
            dij = min(probs, key=lambda p: p.free_min)          # klasik: trafiksiz en yakın kapı

            t0 = hour * 60
            mdp_t, exp_t, dij_t, fallbacks = [], [], [], 0
            for i in range(args.samples):
                sc = Scenario(args.seed * 1_000_003 + i, args.corr)
                dij_t.append(simulate_fixed(dij.full_agent, dij.full_graph, dij.free_path, t0, sc))
                exp_t.append(simulate_fixed(exp_d.full_agent, exp_d.full_graph, exp_d.exp_path, t0, sc, use_exp_key=True))
                m, fb = simulate_policy(mdp, t0, sc)
                mdp_t.append(m)
                fallbacks += fb
            dij_mean = sum(dij_t) / len(dij_t)
            exp_mean = sum(exp_t) / len(exp_t)
            dij_p90 = sorted(dij_t)[int(0.9 * (len(dij_t) - 1))]
            exp_p90 = sorted(exp_t)[int(0.9 * (len(exp_t) - 1))]
            mdp_p90 = sorted(mdp_t)[int(0.9 * (len(mdp_t) - 1))]
            row = dict(origin=name, hour=hour, mdp_gate=mdp.gate, exp_gate=exp_d.gate, dij_gate=dij.gate,
                       mdp_mean=sum(mdp_t) / len(mdp_t), exp_mean=exp_mean, dij_mean=dij_mean,
                       mdp_p90=mdp_p90, exp_p90=exp_p90, dij_p90=dij_p90, fallbacks=fallbacks)
            for s in args.slack:
                budget = s * dij_mean
                row[f"mdp_late_{s:g}"] = sum(x > budget for x in mdp_t) / len(mdp_t)
                row[f"exp_late_{s:g}"] = sum(x > budget for x in exp_t) / len(exp_t)
                row[f"dij_late_{s:g}"] = sum(x > budget for x in dij_t) / len(dij_t)
                row[f"mdp_latemin_{s:g}"] = sum(max(0.0, x - budget) for x in mdp_t) / len(mdp_t)
                row[f"exp_latemin_{s:g}"] = sum(max(0.0, x - budget) for x in exp_t) / len(exp_t)
                row[f"dij_latemin_{s:g}"] = sum(max(0.0, x - budget) for x in dij_t) / len(dij_t)
            rows.append(row)
            print(f"{name:17s} {int(hour):02d}:{int(round(hour % 1 * 60)):02d}  "
                  f"MDP {row['mdp_mean']:5.1f} [{mdp.gate:5s}]  "
                  f"ExpDij {exp_mean:5.1f} [{exp_d.gate:5s}]  "
                  f"Klasik {dij_mean:5.1f} [{dij.gate:5s}]  "
                  f"geç (x{args.slack[-1]:g}): "
                  f"{_fmt_pct(row[f'mdp_late_{args.slack[-1]:g}'])} / "
                  f"{_fmt_pct(row[f'exp_late_{args.slack[-1]:g}'])} / "
                  f"{_fmt_pct(row[f'dij_late_{args.slack[-1]:g}'])}",
                  flush=True)

    if not rows:
        print("Hiç yolculuk değerlendirilemedi.")
        return

    print(f"\n=== Özet: {args.mode}, {args.day}, {args.weather}, korelasyon {args.corr:g}, {len(rows)} yolculuk x {args.samples} senaryo "
          f"({time.time() - t_start:.0f} sn) ===")
    print(f"Ortalama süre  MDP {sum(r['mdp_mean'] for r in rows) / len(rows):.1f} dk | "
          f"Exp-Dijkstra {sum(r['exp_mean'] for r in rows) / len(rows):.1f} dk | "
          f"Klasik Dijkstra {sum(r['dij_mean'] for r in rows) / len(rows):.1f} dk | "
          f"P90 {sum(r['mdp_p90'] for r in rows) / len(rows):.1f} / "
          f"{sum(r['exp_p90'] for r in rows) / len(rows):.1f} / "
          f"{sum(r['dij_p90'] for r in rows) / len(rows):.1f} dk")
    print(f"{'Bütçe':>14s} | {'Geç MDP':>8s} {'ExpDij':>8s} {'Klasik':>8s} {'İyil.':>7s} | "
          f"{'Gecikme MDP':>11s} {'ExpDij':>8s} {'Klasik':>8s} {'İyil.':>7s}")
    for s in args.slack:
        ml = sum(r[f"mdp_late_{s:g}"] for r in rows) / len(rows)
        el = sum(r[f"exp_late_{s:g}"] for r in rows) / len(rows)
        dl = sum(r[f"dij_late_{s:g}"] for r in rows) / len(rows)
        mm = sum(r[f"mdp_latemin_{s:g}"] for r in rows) / len(rows)
        em = sum(r[f"exp_latemin_{s:g}"] for r in rows) / len(rows)
        dm = sum(r[f"dij_latemin_{s:g}"] for r in rows) / len(rows)
        imp_l = (dl - ml) / dl if dl > 0 else 0.0
        imp_m = (dm - mm) / dm if dm > 0 else 0.0
        print(f"{'x' + format(s, 'g') + ' Dijkstra':>14s} | {_fmt_pct(ml):>8s} {_fmt_pct(el):>8s} "
              f"{_fmt_pct(dl):>8s} {_fmt_pct(imp_l):>7s} | {mm:8.2f} dk {em:5.2f} dk "
              f"{dm:5.2f} dk {_fmt_pct(imp_m):>7s}")
    fb = sum(r["fallbacks"] for r in rows)
    if fb:
        print(f"Not: {fb} senaryoda politika döngüye girdi; kalan yol trafiksiz en kısa yolla tamamlandı.")
    if skipped:
        print(f"Atlanan (yol ağı/hat dışında): {', '.join(skipped)}")

    if args.csv:
        with open(args.csv, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0]))
            w.writeheader()
            w.writerows(rows)
        print(f"CSV yazıldı: {args.csv}")


if __name__ == "__main__":
    main()
