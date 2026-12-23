"""Tınaztepe rota planlayıcı: harita arayüzü (K3) için tek giriş noktası (K2).

Kampüsün AKTİF iki girişi (core/campus.py, OSM + ESHOT GTFS ile doğrulandı):
    * "hukuk": Hukuk Fakültesi kapısı (Doğuş Cd. / Beş Selviler). 171, 304, 353, 465, 470-472, 476, 490, 515, 676, 878...
    * "ust"  : Üst giriş / Doğu Kapısı (Mühendislik, "Kampüs Çıkış" durakları). 290, 390, 690.
    * "auto" : Her iki aktif kapıyı değerlendirip en hızlı/güvenilir olanı seçer (varsayılan).
Batı Kapısı Buca Metrosu inşaatı nedeniyle kapalıdır (yol ve hat bazında devre dışı).

Kullanım:
    from core.planner import plan_route
    sonuc = plan_route(lat, lon, hour=8, day_type="weekday", mode="transit", weather="clear", gate="auto")
"""
from __future__ import annotations

import os
import re
from dataclasses import asdict, dataclass, field
from typing import Dict, List, Tuple

import networkx as nx

try:
    from core.campus import ACTIVE_GATES, CAMPUS_CENTER, CAMPUS_STOPS, dist_m, resolve_gates
    from core.delay_model import DelayMatrix, weather_traffic_factor
    from core.graph_adapter import (corridor_subgraph, free_flow_minutes,
                                    load_drive_graph, nearest_node)
    from core.mdp_agent import RoutingMDPAgent, TinaztepeAction, TinaztepeMDPState
    from core.transit_shapes import transit_path_coords
    from core.transit_graph import (attach_campus_goal, attach_point,
                                    build_transit_graph, load_patterns)
except ImportError:  # pragma: no cover
    from campus import ACTIVE_GATES, CAMPUS_CENTER, CAMPUS_STOPS, dist_m, resolve_gates
    from delay_model import DelayMatrix, weather_traffic_factor
    from graph_adapter import (corridor_subgraph, free_flow_minutes,
                               load_drive_graph, nearest_node)
    from mdp_agent import RoutingMDPAgent, TinaztepeAction, TinaztepeMDPState
    from transit_shapes import transit_path_coords
    from transit_graph import (attach_campus_goal, attach_point,
                               build_transit_graph, load_patterns)

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
_RAW_ROAD = os.path.join(ROOT, "data", "izmir_full_drive.graphml")
_COMPACT_ROAD = os.path.join(ROOT, "deploy_data", "izmir_full_drive.compact.json.gz")
ROAD_PATH = _COMPACT_ROAD if os.path.exists(_COMPACT_ROAD) else _RAW_ROAD
GTFS_ROOT = os.path.join(ROOT, "data", "gtfs_izmir")
MAX_ROAD_SNAP_KM = 2.0  # En yakın yola bu mesafeden uzaksa nokta kapsam dışıdır (deniz / dış ilçe)

# Geriye dönük uyumluluk: kapılar core/campus.py içinde tanımlıdır
TINAZTEPE_GATES: Dict[str, Tuple[str, float, float]] = {
    k: (g.label, g.lat, g.lon) for k, g in ACTIVE_GATES.items()
}
TINAZTEPE: Tuple[float, float] = CAMPUS_CENTER  # harita merkezi

_cache: Dict[str, object] = {}
_LINESTRING_RE = re.compile(r"(-?\d+\.\d+)\s+(-?\d+\.\d+)")


@dataclass
class RouteResult:
    """Planlayıcı çıktısı (Streamlit + Folium arayüzü ve değerlendirme için)."""
    mode: str
    hour: float
    day_type: str
    weather: str
    entry_gate: str                # Seçilen aktif kampüs girişi (okunabilir ad)
    gate_key: str                  # 'hukuk' | 'ust'
    expected_min: float            # MDP beklenen varış süresi (dk)
    free_flow_min: float           # Klasik Dijkstra'nın trafiksiz varsaydığı süre (dk)
    baseline_expected_min: float   # Klasik Dijkstra rotasının o saatteki gerçek beklenen süresi (dk)
    distance_km: float = 0.0
    coords: List[Tuple[float, float]] = field(default_factory=list)           # MDP rotası (lat, lon)
    baseline_coords: List[Tuple[float, float]] = field(default_factory=list)  # Dijkstra rotası (lat, lon)
    lines: List[str] = field(default_factory=list)                            # binilen hatlar
    steps: List[str] = field(default_factory=list)                            # adım adım özet
    traffic_source: str = ""                                                  # aktif trafik veri kaynağı
    baseline_lines: List[str] = field(default_factory=list)                   # Dijkstra'nın bindiği hatlar

    @property
    def delay_min(self) -> float:
        """Belirsizliğin eklediği beklenen gecikme (dk)."""
        return self.expected_min - self.free_flow_min

    @property
    def improvement_pct(self) -> float:
        """Klasik Dijkstra rotasına kıyasla işaretli süre iyileşme oranı (%).

        Pozitif değer MDP'nin daha hızlı olduğunu, negatif değer daha yavaş olduğunu,
        0.0 ise iki rotanın eşit beklenen sürede olduğunu gösterir.
        """
        if self.baseline_expected_min <= 0:
            return 0.0
        return (self.baseline_expected_min - self.expected_min) / self.baseline_expected_min * 100.0

    def to_dict(self) -> dict:
        d = asdict(self)
        d["delay_min"] = round(self.delay_min, 2)
        d["improvement_pct"] = round(self.improvement_pct, 2)
        return d


def _delay_fns(day_type: str, hour: float, weather: str = "clear"):
    matrix = DelayMatrix.for_query(
        day_type="weekday" if day_type == "weekday" else "weekend",
        hour=hour,
        weather=weather,
    )
    t_fn, d_fn, h_fn = matrix.agent_functions_full()
    return t_fn, d_fn, h_fn, matrix.source_label


def _edge_coords_car(g: nx.MultiDiGraph, u, v, k: int) -> List[Tuple[float, float]]:
    """Kenar üzerindeki gerçek yol kıvrımlarını (lat, lon) döndürür."""
    geom = g[u][v][k].get("geometry", "")
    if geom and "LINESTRING" in geom:
        pts = [(float(lat), float(lon)) for lon, lat in _LINESTRING_RE.findall(geom)]
        if pts:
            return pts
    return [(g.nodes[u]["y"], g.nodes[u]["x"]), (g.nodes[v]["y"], g.nodes[v]["x"])]


def _evaluate_edges(agent: RoutingMDPAgent, g: nx.MultiDiGraph,
                    edges: List[Tuple[object, object, int]],
                    start_min: float, mode: str) -> float:
    """Verilen kenar dizisinin tam olasılıksal beklenen süresini (dk) hesaplar.

    MDP ve klasik Dijkstra rotaları BİREBİR aynı değerlendiriciyle ölçülür: varış
    zamanı dağılımı 1 dakikalık kovalarda taşınarak saat sınırlarındaki (örn. 18:59 -> 19:00)
    ortalama-saat sapması (Jensen eşitsizliği) ve 5 dk VI kova farkı ortadan kaldırılır.
    """
    dist: Dict[int, float] = {int(round(start_min)): 1.0}
    total = 0.0
    for u, v, k in edges:
        ed = g[u][v][k]
        a_type = agent._action_type_for(ed)
        act = TinaztepeAction(a_type, v, k)
        hour_cache: Dict[int, List[Tuple[float, float]]] = {}
        new_dist: Dict[int, float] = {}
        for t_min_i, prob in dist.items():
            h = (t_min_i // 60) % 24
            outs = hour_cache.get(h)
            if outs is None:
                raw = agent.get_transition_states_and_probs(
                    TinaztepeMDPState(u, float(t_min_i), mode), act
                )
                outs = [(p, c) for _, p, c in raw]
                hour_cache[h] = outs
            for p, c in outs:
                w = prob * p
                total += w * c
                nxt_i = int(round(t_min_i + c))
                new_dist[nxt_i] = new_dist.get(nxt_i, 0.0) + w
        dist = new_dist
    return total


def _evaluate_dijkstra_path(agent: RoutingMDPAgent, g: nx.MultiDiGraph,
                            path_nodes: list, start_min: float, mode: str) -> float:
    """Klasik Dijkstra'nın seçtiği statik rotanın, o saatteki olasılıksal beklenen süresini hesaplar."""
    edges = [
        (u, v, min(g[u][v].items(), key=lambda kv: kv[1].get("free_min", 1e9))[0])
        for u, v in zip(path_nodes, path_nodes[1:])
    ]
    return _evaluate_edges(agent, g, edges, start_min, mode)


def _path_lines(g: nx.MultiDiGraph, nodes: list) -> List[str]:
    """Düğüm dizisindeki araç içi kesimlerin hat adları (sırasıyla, her biniş bir kez)."""
    out: List[str] = []
    prev = None
    for n in nodes:
        if isinstance(n, tuple) and n and n[0] == "B":
            if prev is None or prev[1] != n[1]:
                out.append(str(g.nodes[n].get("line", "")))
            prev = n
        else:
            prev = None
    return out


def _summarize_transit_steps(g: nx.MultiDiGraph, nodes: list, actions: list,
                             gate_label: str) -> Tuple[List[str], List[str]]:
    """Toplu taşıma rotası için okunabilir adım adım yol tarifi ve hat listesi üretir."""
    steps: List[str] = []
    lines: List[str] = []
    i = 0
    while i < len(actions):
        u, a = nodes[i], actions[i]
        v = a.target
        ed = g[u][v][a.edge_key]
        if (u[0] == "P" and v[0] == "S") or (u[0] == "S" and v[0] == "S"):
            walk_total = 0.0
            start_from_origin = (u[0] == "P")
            j = i
            dest_name = g.nodes[v]["name"]
            while j < len(actions) and (
                (nodes[j][0] == "P" and actions[j].target[0] == "S")
                or (nodes[j][0] == "S" and actions[j].target[0] == "S")
            ):
                walk_total += g[nodes[j]][actions[j].target][actions[j].edge_key]["walk_min"]
                dest_name = g.nodes[actions[j].target]["name"]
                j += 1
            if walk_total >= 0.5:
                prefix = "Başlangıçtan" if start_from_origin else "Aktarma için"
                steps.append(f"{prefix} {walk_total:.0f} dk yürü → {dest_name}")
            i = j
        elif u[0] == "S" and v[0] == "B":
            raw_line = str(g.nodes[v]["line"])
            board_stop = g.nodes[u]["name"]
            wait = ed["wait_min"]
            ride = 0.0
            stops_cnt = 0
            j = i + 1
            last_stop = board_stop
            while j < len(actions) and nodes[j][0] == "B" and actions[j].target[0] == "B":
                e2 = g[nodes[j]][actions[j].target][actions[j].edge_key]
                ride += e2["in_vehicle_min"]
                stops_cnt += 1
                last_stop = g.nodes[actions[j].target]["name"]
                j += 1
            # İZBAN GTFS hat adındaki son durak ("Çiğli-Aliağa" vb.) kullanıcıyı yanıltmasın
            line = f"İZBAN ({board_stop} → {last_stop})" if raw_line.startswith("İZBAN") else raw_line
            lines.append(line)
            steps.append(f"{line} hattına bin ({board_stop}, ort. bekleme ~{wait:.0f} dk, {stops_cnt} durak / {ride:.0f} dk) → {last_stop}")
            i = j
        elif u[0] == "B" and v[0] == "S":
            steps.append(f"Araçtan in / aktarma ({g.nodes[v]['name']})")
            i += 1
        elif v[0] == "P":
            if ed["walk_min"] >= 0.5:
                steps.append(f"{ed['walk_min']:.0f} dk yürü → {gate_label}")
            else:
                steps.append(f"Varış → {gate_label}")
            i += 1
        else:
            i += 1
    return steps, lines


def _plan_car_gate(lat: float, lon: float, hour: float, day_type: str,
                   weather: str, gate_key: str) -> RouteResult:
    gate = ACTIVE_GATES[gate_key]
    if "road" not in _cache or _cache.get("road_path") != ROAD_PATH:
        _cache["road"] = load_drive_graph(ROAD_PATH, skip_closed=True)
        _cache["road_path"] = ROAD_PATH
    g = _cache["road"]
    origin = nearest_node(g, lat, lon)
    snap_km = dist_m(lat, lon, g.nodes[origin]["y"], g.nodes[origin]["x"]) / 1000.0
    if snap_km > MAX_ROAD_SNAP_KM:
        raise ValueError(
            f"Seçilen nokta yüklü kentsel İzmir yol ağı kapsamı dışında "
            f"(en yakın yola {snap_km:.1f} km). Lütfen kentsel İzmir sınırları içinde bir konum seçin."
        )
    goal = nearest_node(g, gate.lat, gate.lon)
    base = free_flow_minutes(g, origin, goal)
    dijk_nodes = nx.shortest_path(g, origin, goal, weight="free_min")

    sub = corridor_subgraph(g, origin, goal, slack=1.22 if base < 14 else 1.15, extra_min=2.0)
    t_fn, d_fn, h_fn, src_label = _delay_fns(day_type, hour, weather)
    agent = RoutingMDPAgent(sub, goal, traffic_fn=t_fn, delay_fn=d_fn, heavy_prob_fn=h_fn,
                            weather_traffic_factor=weather_traffic_factor(weather))
    start = TinaztepeMDPState(origin, hour * 60, "car")
    agent.value_iteration(start, horizon_min=max(45.0, base * 3.0))
    actions = agent.extract_policy(start, max_steps=3000)
    nodes = [origin] + [a.target for a in actions]
    if nodes[-1] != goal:
        rest = nx.shortest_path(sub, nodes[-1], goal, weight="free_min")
        for u, v in zip(rest, rest[1:]):
            bk = min(sub[u][v], key=lambda k: sub[u][v][k].get("free_min", 1e9))
            actions.append(TinaztepeAction(agent._action_type_for(sub[u][v][bk]), v, bk))
        nodes = [origin] + [a.target for a in actions]
    coords: List[Tuple[float, float]] = []
    dist_km = 0.0
    motorway_km = 0.0
    for u, a in zip(nodes, actions):
        ed = sub[u][a.target][a.edge_key]
        seg = _edge_coords_car(sub, u, a.target, a.edge_key)
        coords.extend(seg if not coords else seg[1:])
        dist_km += ed["length_km"]
        if ed.get("highway") in ("motorway", "motorway_link"):
            motorway_km += ed["length_km"]

    base_coords: List[Tuple[float, float]] = []
    for u, v in zip(dijk_nodes, dijk_nodes[1:]):
        bk = min(g[u][v], key=lambda k: g[u][v][k]["free_min"])
        seg = _edge_coords_car(g, u, v, bk)
        base_coords.extend(seg if not base_coords else seg[1:])

    mdp_edges = [(u, a.target, a.edge_key) for u, a in zip(nodes, actions)]
    exp_min = _evaluate_edges(agent, sub, mdp_edges, hour * 60, "car")
    full_agent = RoutingMDPAgent(g, goal, traffic_fn=t_fn, delay_fn=d_fn, heavy_prob_fn=h_fn,
                            weather_traffic_factor=weather_traffic_factor(weather))
    base_exp = _evaluate_dijkstra_path(full_agent, g, dijk_nodes, hour * 60, "car")
    steps = [
        f"Trafik veri kaynağı: {src_label}",
        f"Hedef kapı: {gate.label} (Batı Kapısı metro çalışması nedeniyle kapalı)",
        f"Toplam mesafe: {dist_km:.1f} km ({len(actions)} yol segmenti)",
    ]
    if motorway_km >= 0.5:
        steps.append(f"İzmir Çevreyolu kullanımı: {motorway_km:.1f} km (ışıksız, çok şeritli otoyol)")
    steps.extend([
        f"Trafiksiz (serbest akış) süre: {base:.1f} dk",
        f"Beklenen trafik gecikmesi: +{max(0.0, exp_min - base):.1f} dk ({day_type}, {int(hour):02d}:00, {weather})",
        f"Klasik Dijkstra rotası bu saatte: {base_exp:.1f} dk | MDP önerisi: {exp_min:.1f} dk",
    ])
    return RouteResult(
        mode="car", hour=hour, day_type=day_type, weather=weather,
        entry_gate=gate.label, gate_key=gate_key,
        expected_min=exp_min, free_flow_min=base, baseline_expected_min=base_exp,
        distance_km=round(dist_km, 2), coords=coords, baseline_coords=base_coords,
        lines=[], steps=steps, traffic_source=src_label,
    )


def _plan_transit_gate(lat: float, lon: float, hour: float, day_type: str,
                       weather: str, gate_key: str, dest_stop: str = "") -> RouteResult:
    """dest_stop verilirse varış, kampüs içindeki o durak olur (kapı seçimi gerekmez)."""
    gate = ACTIVE_GATES.get(gate_key, ACTIVE_GATES["hukuk"])
    stops = CAMPUS_STOPS[dest_stop] if dest_stop else gate.campus_stops
    arrival = dest_stop if dest_stop else (gate.arrival_label or gate.label)
    entry = f"{dest_stop} durağı" if dest_stop else gate.label
    gtfs_day = day_type if day_type in ("weekday", "saturday", "sunday") else "weekday"
    key = f"patterns_{gtfs_day}"
    if key not in _cache:
        _cache[key] = load_patterns(GTFS_ROOT, gtfs_day)
    g = build_transit_graph(_cache[key], int(hour))
    origin = attach_point(g, lat, lon, goal=False)
    # Kapıya yalnızca o kapıya hizmet eden duraklar bağlanır (strict yarıçap)
    # Varış: kapıdan giren hatların kampüs içindeki ilk durağı (kapıya geri yürünmez)
    goal = attach_campus_goal(g, stops, name=arrival)
    if goal is None and dest_stop:
        raise ValueError(f"Bu saatte {dest_stop} durağına sefer bulunamadı.")
    if goal is None:
        goal = attach_point(g, gate.lat, gate.lon, goal=True,
                            radius_m=gate.attach_radius_m, strict=True, name=gate.label)
    try:
        base = nx.shortest_path_length(g, origin, goal, weight="free_min")
        dijk_nodes = nx.shortest_path(g, origin, goal, weight="free_min")
    except nx.NetworkXNoPath:
        raise ValueError(f"Bu saatte {entry} için toplu taşıma bağlantısı bulunamadı.")

    sub = corridor_subgraph(g, origin, goal, slack=1.15, extra_min=3.0)
    t_fn, d_fn, h_fn, src_label = _delay_fns(day_type, hour, weather)
    agent = RoutingMDPAgent(sub, goal, traffic_fn=t_fn, delay_fn=d_fn, heavy_prob_fn=h_fn,
                            weather_traffic_factor=weather_traffic_factor(weather))
    start = TinaztepeMDPState(origin, hour * 60, "transit")
    agent.value_iteration(start, horizon_min=max(60.0, base * 2.0 + 30.0))
    actions = agent.extract_policy(start, max_steps=3000)
    nodes = [origin] + [a.target for a in actions]
    if nodes[-1] != goal:
        rest = nx.shortest_path(sub, nodes[-1], goal, weight="free_min")
        for u, v in zip(rest, rest[1:]):
            bk = min(sub[u][v], key=lambda k: sub[u][v][k].get("free_min", 1e9))
            actions.append(TinaztepeAction(agent._action_type_for(sub[u][v][bk]), v, bk))
        nodes = [origin] + [a.target for a in actions]
    # Çizim: araç içi kesimler GTFS güzergâhı (shapes.txt) üzerinden; süreler bundan etkilenmez
    pats = _cache[key]["patterns"]
    coords = transit_path_coords(sub, nodes, pats, GTFS_ROOT)
    base_coords = transit_path_coords(g, dijk_nodes, pats, GTFS_ROOT)
    steps, lines = _summarize_transit_steps(sub, nodes, actions, arrival)
    mdp_edges = [(u, a.target, a.edge_key) for u, a in zip(nodes, actions)]
    exp_min = _evaluate_edges(agent, sub, mdp_edges, hour * 60, "transit")
    full_agent = RoutingMDPAgent(g, goal, traffic_fn=t_fn, delay_fn=d_fn, heavy_prob_fn=h_fn,
                            weather_traffic_factor=weather_traffic_factor(weather))
    base_exp = _evaluate_dijkstra_path(full_agent, g, dijk_nodes, hour * 60, "transit")
    return RouteResult(
        mode="transit", hour=hour, day_type=day_type, weather=weather,
        entry_gate=entry, gate_key="durak" if dest_stop else gate_key,
        expected_min=exp_min, free_flow_min=base, baseline_expected_min=base_exp,
        distance_km=0.0, coords=coords, baseline_coords=base_coords,
        lines=lines, steps=steps, traffic_source=src_label,
        baseline_lines=_path_lines(g, dijk_nodes),
    )


def _merge_independent_dijkstra(results: List[RouteResult]) -> RouteResult:
    """MDP en düşük beklenen süreli kapıyı, klasik Dijkstra ise kendi trafiksiz
    (free_flow_min) en kısa kapısını bağımsız seçer."""
    best_mdp = min(results, key=lambda r: r.expected_min)
    best_dijk = min(results, key=lambda r: r.free_flow_min)
    if best_dijk.gate_key != best_mdp.gate_key:
        best_mdp.free_flow_min = best_dijk.free_flow_min
        best_mdp.baseline_expected_min = best_dijk.baseline_expected_min
        best_mdp.baseline_coords = best_dijk.baseline_coords
        best_mdp.baseline_lines = best_dijk.baseline_lines
        if best_mdp.mode == "car" and best_mdp.steps:
            best_mdp.steps[-1] = (
                f"Klasik Dijkstra rotası ({best_dijk.entry_gate}): "
                f"{best_dijk.baseline_expected_min:.1f} dk | "
                f"MDP önerisi ({best_mdp.entry_gate}): {best_mdp.expected_min:.1f} dk"
            )
    return best_mdp


def plan_car(lat: float, lon: float, hour: float, day_type: str = "weekday",
             weather: str = "clear", gate: str = "auto") -> RouteResult:
    """Araba ile açık kampüs girişlerinden en hızlısına (veya seçilen kapıya) rota."""
    results = [_plan_car_gate(lat, lon, hour, day_type, weather, k) for k in resolve_gates(gate)]
    return _merge_independent_dijkstra(results)


def plan_transit(lat: float, lon: float, hour: float, day_type: str = "weekday",
                 weather: str = "clear", gate: str = "auto", dest_stop: str = "") -> RouteResult:
    """ESHOT + İZBAN + Metro + Tramvay ile açık kapılardan en hızlısına (ya da seçilen durağa) rota."""
    if dest_stop:
        return _plan_transit_gate(lat, lon, hour, day_type, weather, "hukuk", dest_stop=dest_stop)
    results: List[RouteResult] = []
    last_err = None
    for k in resolve_gates(gate):
        try:
            results.append(_plan_transit_gate(lat, lon, hour, day_type, weather, k))
        except ValueError as e:
            last_err = e
    if not results:
        raise last_err or ValueError("Toplu taşıma bağlantısı bulunamadı.")
    return _merge_independent_dijkstra(results)


def plan_route(lat: float, lon: float, hour: float, day_type: str = "weekday",
               mode: str = "car", weather: str = "clear", gate: str = "auto",
               dest_stop: str = "") -> RouteResult:
    """Arayüzün çağıracağı genel fonksiyon (mode: 'car'|'transit', gate: 'auto'|'hukuk'|'ust',
    dest_stop: toplu taşımada kampüs içi iniş durağı, boşsa ilk kampüs durağı)."""
    if mode == "car":
        return plan_car(lat, lon, hour, day_type, weather, gate)
    if mode == "transit":
        return plan_transit(lat, lon, hour, day_type, weather, gate, dest_stop)
    raise ValueError("mode 'car' veya 'transit' olmalıdır.")


if __name__ == "__main__":
    import time
    places = [("Bornova", 38.4660, 27.2150), ("Konak", 38.4189, 27.1287),
              ("Karşıyaka", 38.4592, 27.1100), ("Gaziemir", 38.3190, 27.1330),
              ("Şirinyer", 38.3910, 27.1540), ("Buca Koop", 38.3780, 27.1820)]
    for name, la, lo in places:
        for mode in ("car", "transit"):
            t = time.time()
            try:
                r = plan_route(la, lo, 8, "weekday", mode, "clear", "auto")
                extra = f" | hatlar: {', '.join(r.lines)}" if r.lines else f" | {r.distance_km} km"
                print(f"{name:10s} {mode:7s} 08:00 [{r.gate_key}] MDP={r.expected_min:5.1f} dk | "
                      f"Dijkstra={r.baseline_expected_min:5.1f} dk ({time.time()-t:4.1f}s){extra}",
                      flush=True)
                if mode == "transit":
                    for st in r.steps:
                        print("   -", st, flush=True)
            except ValueError as e:
                print(f"{name:10s} {mode:7s} hata: {e}", flush=True)
