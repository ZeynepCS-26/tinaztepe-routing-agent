"""OSMnx yol grafını MDP ajanının kenar sözleşmesine çeviren adaptör (K2).

Özellikler:
  * Hem ham GraphML (`.graphml` / `.graphml.gz`) hem de canlı ortam için üretilmiş
    hafif sıkıştırılmış paket (`.compact.json.gz` - ~6-8 MB, hızlı ve düşük RAM) okur.
  * Metro inşaatı nedeniyle kapalı olan Batı Kapısı kenarlarını filtreler.
  * Gerçek şehir graflarında ana güçlü bağlı bileşen (Strongly Connected Component)
    dışındaki kopuk çıkmaz/özel servis düğümlerini temizleyerek %100 rota bağlantısı sağlar.
  * Koridor alt grafında İzmir Çevreyolu (`motorway` / `trunk`) halkasını korur;
    böylece yoğun saatte ışıksız ve çok şeritli Çevreyolu seçeneği asla budanmaz.
"""
from __future__ import annotations

import gzip
import json
import math
import re
import unicodedata
from typing import Dict, Hashable, Tuple

import networkx as nx

try:
    from core.campus import in_closed_gate_zone
except ImportError:  # pragma: no cover
    from campus import in_closed_gate_zone

DEFAULT_SPEED_KPH = 30.0
SIGNAL_WAIT_MIN = 0.55  # trafik ışığı olan düğümde ortalama bekleme (dk)

_TR_MAP = str.maketrans("çğıöşüâîû", "cgiosuaiu")
_STRIP_WORDS = ("caddesi", "cad.", "bulvari", "blv.", "sokagi", "sokak", "sk.", "yanyolu", "yanyol")
_ROAD_ALIASES = {"caherdudayev": "cahardudayev", "havalimanisosesi": "akcay"}
_INT_RE = re.compile(r"\d+")


def _is_closed_edge(mid_lat: float, mid_lon: float) -> bool:
    """Kenar, Buca Metrosu inşaatı nedeniyle kapalı kapının (core/campus.py) bölgesinde mi?"""
    return in_closed_gate_zone(mid_lat, mid_lon)


def normalize_road_key(name: str) -> str:
    """OSM yol adını İZUM cadde profiliyle O(1) eşleştirmek için normalize eder."""
    if not name:
        return ""
    s = unicodedata.normalize("NFKC", str(name).lower()).translate(_TR_MAP)
    for w in _STRIP_WORDS:
        s = s.replace(w, "")
    key = re.sub(r"[^a-z0-9]", "", s)
    return _ROAD_ALIASES.get(key, key)


def _to_float(value, default: float) -> float:
    try:
        return float(value)
    except (TypeError, ValueError):
        return default


def _parse_lanes(raw_lanes, hw: str) -> int:
    if raw_lanes is not None:
        nums = [int(x) for x in _INT_RE.findall(str(raw_lanes)) if 1 <= int(x) <= 8]
        if nums:
            return max(nums)
    if hw == "motorway":
        return 3
    if hw in ("trunk", "primary", "motorway_link"):
        return 2
    return 1


def _keep_main_scc(g: nx.MultiDiGraph) -> nx.MultiDiGraph:
    """Büyük yol ağlarında kopuk adacıkları temizler ve Çevreyolu/arter indeksini önbelleğe alır."""
    if g.number_of_nodes() > 100:
        main_nodes = max(nx.strongly_connected_components(g), key=len)
        if len(main_nodes) != g.number_of_nodes():
            g = g.subgraph(main_nodes).copy()
    fast_hws = {"motorway", "motorway_link", "trunk", "trunk_link", "primary", "primary_link", "secondary"}
    fast_nodes = set()
    for u, v, d in g.edges(data=True):
        if d.get("highway") in fast_hws:
            fast_nodes.add(u)
            fast_nodes.add(v)
    g.graph["fast_nodes"] = fast_nodes
    return g


def save_compact_graph(g: nx.MultiDiGraph, out_gz_path: str) -> None:
    """İşlenmiş yol grafını canlı ortam için düşük boyutlu `.compact.json.gz` olarak kaydeder."""
    nodes = [[str(n), round(float(d["x"]), 6), round(float(d["y"]), 6)] for n, d in g.nodes(data=True)]
    edges = [
        [
            str(u), str(v), int(k),
            round(float(d.get("length_km", 0.0)), 4),
            round(float(d.get("speed_kph", DEFAULT_SPEED_KPH)), 1),
            round(float(d.get("signal_wait_min", 0.0)), 2),
            str(d.get("highway", "")),
            int(d.get("lanes", 1)),
            str(d.get("name", "")),
            str(d.get("geometry", "")),
        ]
        for u, v, k, d in g.edges(keys=True, data=True)
    ]
    payload = {"nodes": nodes, "edges": edges}
    with gzip.open(out_gz_path, "wt", encoding="utf-8", compresslevel=9) as f:
        json.dump(payload, f, ensure_ascii=False, separators=(",", ":"))


def _load_compact_graph(gz_path: str, skip_closed: bool = True) -> nx.MultiDiGraph:
    with gzip.open(gz_path, "rt", encoding="utf-8") as f:
        payload = json.load(f)
    g = nx.MultiDiGraph()
    for n, x, y in payload["nodes"]:
        g.add_node(n, x=float(x), y=float(y))
    for u, v, k, length_km, speed, wait, hw, lanes, raw_name, geom in payload["edges"]:
        un, vn = g.nodes[u], g.nodes[v]
        mid_lat = 0.5 * (un["y"] + vn["y"])
        mid_lon = 0.5 * (un["x"] + vn["x"])
        if skip_closed and _is_closed_edge(mid_lat, mid_lon):
            continue
        g.add_edge(
            u, v, int(k), mode="drive", length_km=float(length_km), speed_kph=float(speed),
            signal_wait_min=float(wait), highway=hw, lanes=int(lanes), name=raw_name,
            road_key=normalize_road_key(raw_name), mid_lat=mid_lat, mid_lon=mid_lon,
            geometry=geom, free_min=float(length_km) / float(speed) * 60.0 + float(wait),
        )
    return _keep_main_scc(g)


def load_drive_graph(path: str, skip_closed: bool = True) -> nx.MultiDiGraph:
    """Yol grafını (`.compact.json.gz` veya `.graphml`) okuyup ajan sözleşmesine uygun döndürür."""
    if path.endswith(".compact.json.gz"):
        return _load_compact_graph(path, skip_closed=skip_closed)

    raw = nx.read_graphml(path)
    g = nx.MultiDiGraph()
    for n, d in raw.nodes(data=True):
        g.add_node(n, x=float(d["x"]), y=float(d["y"]), highway=d.get("highway", ""))
    for u, v, k, d in raw.edges(keys=True, data=True):
        length_km = _to_float(d.get("length"), 0.0) / 1000.0
        speed = _to_float(d.get("speed_kph"), DEFAULT_SPEED_KPH)
        if speed <= 0:
            speed = DEFAULT_SPEED_KPH
        hw = str(d.get("highway", ""))
        v_node = raw.nodes[v]
        mid_lat = 0.5 * (float(raw.nodes[u]["y"]) + float(v_node["y"]))
        mid_lon = 0.5 * (float(raw.nodes[u]["x"]) + float(v_node["x"]))
        if skip_closed and _is_closed_edge(mid_lat, mid_lon):
            continue
        if hw in ("motorway", "motorway_link"):
            wait = 0.0  # Çevreyolu / otoyolda trafik ışığı yoktur
        elif v_node.get("highway") == "traffic_signals":
            wait = SIGNAL_WAIT_MIN
        elif hw in ("primary", "primary_link", "secondary", "secondary_link", "trunk", "trunk_link", "tertiary") and _to_float(v_node.get("street_count"), 0) >= 3:
            wait = 0.16  # şehir içi ana arter kavşak yavaşlaması
        else:
            wait = 0.0
        raw_name = str(d.get("name", ""))
        lanes = _parse_lanes(d.get("lanes"), hw)
        g.add_edge(
            u, v, k, mode="drive", length_km=length_km, speed_kph=speed,
            signal_wait_min=wait, highway=hw, lanes=lanes, name=raw_name,
            road_key=normalize_road_key(raw_name),
            mid_lat=mid_lat, mid_lon=mid_lon,
            geometry=d.get("geometry", ""),
            free_min=length_km / speed * 60.0 + wait,
        )
    del raw
    return _keep_main_scc(g)


def nearest_node(g: nx.Graph, lat: float, lon: float) -> Hashable:
    """Koordinata en yakın graf düğümünü döndürür (eş dikdörtgensel yaklaşım)."""
    cos_lat = math.cos(math.radians(lat))
    best, best_d = None, float("inf")
    for n, d in g.nodes(data=True):
        dist = (d["y"] - lat) ** 2 + ((d["x"] - lon) * cos_lat) ** 2
        if dist < best_d:
            best, best_d = n, dist
    return best


def free_flow_minutes(g: nx.Graph, source: Hashable, target: Hashable) -> float:
    """Trafiksiz (serbest akış) en kısa süre; klasik Dijkstra taban çizgisi."""
    return nx.shortest_path_length(g, source, target, weight="free_min")


def corridor_subgraph(g: nx.MultiDiGraph, origin: Hashable, goal: Hashable,
                      slack: float = 1.15, extra_min: float = 1.5) -> nx.MultiDiGraph:
    """Origin-goal arasındaki dar sokak koridorunu VE İzmir Çevreyolu/ana arter alternatifini korur.

    Ara sokaklar dar koridorda (`slack`) tutulurken, Çevreyolu ve erişim arterleri (`fast_nodes`)
    daha geniş toleransla (`1.85x + 8 dk`) alt grafta tutulur; böylece hem hesaplama 1-4 saniyede
    biter hem de yoğun saatte Çevreyolu seçeneği asla budanmaz.
    """
    d_from = nx.single_source_dijkstra_path_length(g, origin, weight="free_min")
    d_to = nx.single_source_dijkstra_path_length(g.reverse(copy=False), goal, weight="free_min")
    base = d_from[goal]
    limit = slack * base + extra_min
    hw_limit = 2.0 * base + 10.0
    fast_nodes = g.graph.get("fast_nodes")
    if fast_nodes is None:
        fast_nodes = {
            n for u, v, d in g.edges(data=True)
            if d.get("highway") in ("motorway", "motorway_link", "trunk", "trunk_link", "primary", "primary_link")
            for n in (u, v)
        }

    keep = [
        n for n in d_from
        if n in d_to and (
            d_from[n] + d_to[n] <= limit
            or (n in fast_nodes and d_from[n] + d_to[n] <= hw_limit)
        )
    ]
    return g.subgraph(keep).copy()


def distance_to_goal(g: nx.MultiDiGraph, goal: Hashable) -> Dict[Hashable, float]:
    """Her düğümden hedefe serbest akış süresi (dk); Value Iteration sıralaması için."""
    return nx.single_source_dijkstra_path_length(g.reverse(copy=False), goal, weight="free_min")


def load_stops(path: str) -> Dict[str, Tuple[str, float, float]]:
    """stops.txt -> {stop_id: (ad, enlem, boylam)} (UTF-8)."""
    import csv
    with open(path, encoding="utf-8") as f:
        return {r["stop_id"]: (r["stop_name"], float(r["stop_lat"]), float(r["stop_lon"]))
                for r in csv.DictReader(f)}
