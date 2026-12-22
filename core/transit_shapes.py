"""Toplu taşıma rotalarını haritada gerçek güzergâh üzerinde çizmek için GTFS shapes.txt (K3).

Planlama durak sırası ve tarife süreleriyle yapılır; bu modül yalnızca çizimi düzeltir.
Önceden harita ardışık durakları düz çizgilerle birleştiriyordu: arada durak olmayan uzun
kesimlerde (ör. çevreyolundan giden hatlar) tek bir düz çizgi görünüyordu.

shapes.txt yalnızca ESHOT'ta var; İZBAN, Metro ve Tramvay istasyonlar arası düz çizilir
(istasyonlar sık olduğu için hat zaten doğruya yakın görünür).
"""
from __future__ import annotations

import os
from collections import Counter, defaultdict
from functools import lru_cache
from typing import Dict, List, Optional, Sequence, Tuple

import numpy as np
import pandas as pd

LatLon = Tuple[float, float]
MAX_SNAP_DEG = 0.004  # ~400 m: durak güzergâha bundan uzaksa o güzergâh kullanılmaz


@lru_cache(maxsize=None)
def _shapes_for(folder: str) -> Tuple[Dict[Tuple[str, str], List[np.ndarray]], bool]:
    """(route_id, direction_id) -> o hattın güzergâh dizileri [(lat, lon), ...]."""
    shp_path = os.path.join(folder, "shapes.txt")
    trips_path = os.path.join(folder, "trips.txt")
    if not (os.path.exists(shp_path) and os.path.exists(trips_path)):
        return {}, False
    trips = pd.read_csv(trips_path, dtype=str, usecols=lambda c: c in ("route_id", "direction_id", "shape_id"))
    if "shape_id" not in trips:
        return {}, False
    if "direction_id" not in trips:
        trips["direction_id"] = "0"
    trips["direction_id"] = trips["direction_id"].fillna("0")
    trips = trips.dropna(subset=["shape_id"])
    use: Dict[Tuple[str, str], List[str]] = {}
    for (rid, did), grp in trips.groupby(["route_id", "direction_id"]):
        # En sık kullanılan güzergâhlar önce
        use[(rid, did)] = [s for s, _ in Counter(grp.shape_id).most_common(4)]
    wanted = {s for v in use.values() for s in v}
    sh = pd.read_csv(shp_path, dtype={"shape_id": str},
                     usecols=["shape_id", "shape_pt_lat", "shape_pt_lon", "shape_pt_sequence"])
    sh = sh[sh.shape_id.isin(wanted)].sort_values(["shape_id", "shape_pt_sequence"])
    arrays = {k: g[["shape_pt_lat", "shape_pt_lon"]].to_numpy(dtype=np.float64)
              for k, g in sh.groupby("shape_id", sort=False)}
    out: Dict[Tuple[str, str], List[np.ndarray]] = defaultdict(list)
    for key, sids in use.items():
        for s in sids:
            if s in arrays:
                out[key].append(arrays[s])
    return dict(out), True


def ride_geometry(gtfs_root: str, src: str, route: str, direction: str,
                  board: LatLon, alight: LatLon) -> Optional[List[LatLon]]:
    """Biniş ile iniş durağı arasındaki gerçek güzergâh parçası; bulunamazsa None."""
    shapes, ok = _shapes_for(os.path.join(gtfs_root, src))
    if not ok:
        return None
    cands = shapes.get((route, direction)) or [a for (r, _), v in shapes.items() if r == route for a in v]
    best = None
    for s in cands:
        db = np.hypot(s[:, 0] - board[0], s[:, 1] - board[1])
        da = np.hypot(s[:, 0] - alight[0], s[:, 1] - alight[1])
        i = int(db.argmin())
        # iniş, binişten sonra gelmeli (halka hatlarda ilk uygun nokta)
        if i >= len(s) - 1:
            continue
        j = i + 1 + int(da[i + 1:].argmin())
        err = db[i] + da[j]
        if db[i] > MAX_SNAP_DEG or da[j] > MAX_SNAP_DEG:
            continue
        if best is None or err < best[0]:
            best = (err, s[i:j + 1])
    if best is None:
        return None
    pts = [tuple(p) for p in best[1]]
    return [board] + pts + [alight]


def transit_path_coords(g, nodes: Sequence, patterns: Sequence[dict], gtfs_root: str) -> List[LatLon]:
    """Planlanan düğüm dizisini çizim koordinatlarına çevirir; araç içi kesimler güzergâh üzerinden."""
    coords: List[LatLon] = []
    i, n = 0, len(nodes)
    while i < n:
        node = nodes[i]
        d = g.nodes[node]
        here = (d["lat"], d["lon"])
        if isinstance(node, tuple) and node and node[0] == "B":
            pi = node[1]
            j = i
            while j + 1 < n and isinstance(nodes[j + 1], tuple) and nodes[j + 1][0] == "B" and nodes[j + 1][1] == pi:
                j += 1
            if j > i:
                end = (g.nodes[nodes[j]]["lat"], g.nodes[nodes[j]]["lon"])
                p = patterns[pi] if 0 <= pi < len(patterns) else None
                geom = None
                if p is not None:
                    try:
                        geom = ride_geometry(gtfs_root, p["src"], p["route"], p.get("dir", "0"), here, end)
                    except Exception:
                        geom = None
                if geom is None:
                    geom = [(g.nodes[nodes[k]]["lat"], g.nodes[nodes[k]]["lon"]) for k in range(i, j + 1)]
                coords.extend(geom if not coords or coords[-1] != geom[0] else geom[1:])
                i = j + 1
                continue
        if not coords or coords[-1] != here:
            coords.append(here)
        i += 1
    return coords
