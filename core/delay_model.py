"""Hibrit İzmir Trafik ve Olasılıksal Gecikme Modeli (İZBB İZUM + Canlı HERE/TomTom).

Veri Katmanları (öncelik sırasıyla):
  1. Canlı Trafik (<=30 dk) / Tarihsel Snapshot (`core/live_traffic.py` - HERE v7 / TomTom Flow):
     Kenarın koordinatında taze canlı hız veya kayıtlı snapshot varsa doğrudan `freeFlow / speed`
     ve `jamFactor` kullanılır; 30 dakikadan eski snapshot'lar açıkça "Tarihsel" olarak etiketlenir.
  2. İzmir Büyükşehir Belediyesi (İZUM) Kalibrasyonu (`data/izum_calibrated_profile.json`):
     * Trafik hız çarpanı (`traffic_multiplier`): YALNIZCA ölçülen hız/süre (19.003) ve kamera
       araç sayımı (28.484) verilerinden türetilir (kaza sayısı hız proxy'si olarak kullanılmaz).
     * Ağır sıkışıklık / olay riski (`heavy_traffic_probability`): 25.480 kaza ve arıza kaydından
       çıkarılan saatlik ve 39 ana cadde bazlı olay olasılığını kullanır.
  3. Yol Sınıfı, Şerit Sayısı ve Buca Metrosu (M2) Şantiye Katmanı:
     Işıksız çok şeritli İzmir Çevreyolu (`motorway`) ile ışıklı şehir içi arterleri ayırır.
"""
from __future__ import annotations

from dataclasses import dataclass, field
import json
import os
from typing import Callable, Dict, Optional, Tuple

try:
    from core.cost_functions import clamp_traffic_multiplier
    from core.graph_adapter import normalize_road_key
    from core.live_traffic import DEFAULT_EMPIRICAL_LABEL, TrafficOverlay, get_traffic_overlay
except ImportError:  # pragma: no cover
    from cost_functions import clamp_traffic_multiplier
    from graph_adapter import normalize_road_key
    from live_traffic import DEFAULT_EMPIRICAL_LABEL, TrafficOverlay, get_traffic_overlay

WEEKDAY, WEEKEND = "weekday", "weekend"
ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
IZUM_PROFILE_PATH = os.path.join(ROOT, "data", "izum_calibrated_profile.json")

WEATHER_FACTORS: Dict[str, Tuple[float, float]] = {
    "clear": (1.00, 1.00),
    "rain": (1.22, 1.35),
    "storm": (1.35, 1.65),
}

# Varsayımsal yol sınıfı duyarlılığı (otoyol vs ışıklı şehir içi arterler)

def weather_traffic_factor(weather: str) -> float:
    """Havanın araç sürelerine çarpanı. Trafik katsayısının 2,5 sınırından SONRA uygulanır;
    böylece zirve saatlerde de yağmur/fırtına süreyi uzatır (önceden sınırda kırpılıyordu)."""
    return WEATHER_FACTORS.get(weather, (1.0, 1.0))[0]


ROAD_CLASS_SCALE: Dict[str, float] = {
    "trunk": 1.20,
    "trunk_link": 1.18,
    "primary": 1.20,
    "primary_link": 1.16,
    "secondary": 1.12,
    "secondary_link": 1.10,
    "motorway": 0.55,       # İzmir Çevreyolu: ışıksız, çok şeritli otoyol
    "motorway_link": 0.78,
    "tertiary": 1.02,
    "residential": 1.00,
    "unclassified": 0.98,
    "living_street": 1.02,
}

# Buca içi lokal şantiye/kampüs yoğunluk bölgeleri (varsayımsal bölgesel katsayı)
IZMIR_HOTSPOTS = (
    (38.31, 38.36, 27.12, 27.17, 1.15),      # Gaziemir - Akçay Cd. / Sarnıç bağlantısı
    (38.380, 38.396, 27.145, 27.175, 1.22),  # Şirinyer - Dokuz Çeşmeler - Hasanağa (Buca Metro şantiyesi)
    (38.368, 38.376, 27.185, 27.200, 1.20),  # Doğuş Cd. / Hukuk kapısı çevresi
    (38.366, 38.371, 27.200, 27.216, 1.15),  # Üst kapı (Kampüs Çıkış) çevresi
    (38.40, 38.43, 27.12, 27.16, 1.14),      # Konak - Yeşildere / Varyant
    (38.44, 38.48, 27.13, 27.20, 1.14),      # Altınyol - Bayraklı / Bornova bağlantısı
)


def _load_izum_profile() -> dict:
    if os.path.exists(IZUM_PROFILE_PATH):
        try:
            with open(IZUM_PROFILE_PATH, encoding="utf-8") as f:
                return json.load(f)
        except (OSError, ValueError):
            pass
    return {}


_IZUM = _load_izum_profile()
_IZUM_INCIDENT_ARTERIES: Dict[str, dict] = _IZUM.get("artery_incident_risk", _IZUM.get("artery_risk", {}))


def _default_traffic() -> Dict[Tuple[str, int], float]:
    """İZUM hız + araç sayımı kalibrasyonundan 24 saatlik trafik çarpanı."""
    table: Dict[Tuple[str, int], float] = {}
    ht = _IZUM.get("hourly_traffic")
    if ht and "weekday" in ht and "weekend" in ht:
        for h in range(24):
            table[(WEEKDAY, h)] = float(ht["weekday"].get(str(h), 1.0))
            table[(WEEKEND, h)] = float(ht["weekend"].get(str(h), 1.0))
        return table

    for h in range(24):
        wd = 1.75 if h in (8, 17, 18) else (1.55 if h in (7, 9, 16, 19) else (1.30 if 10 <= h <= 15 else 1.0))
        we = 1.35 if 12 <= h <= 18 else 1.0
        table[(WEEKDAY, h)] = wd
        table[(WEEKEND, h)] = we
    return table


def _default_incident_prob() -> Dict[Tuple[str, int], float]:
    """İZUM kaza/arıza kayıtlarından 24 saatlik olay kaynaklı gecikme olasılığı."""
    table: Dict[Tuple[str, int], float] = {}
    hi = _IZUM.get("hourly_incident_prob")
    if hi and "weekday" in hi and "weekend" in hi:
        for h in range(24):
            table[(WEEKDAY, h)] = float(hi["weekday"].get(str(h), 0.05))
            table[(WEEKEND, h)] = float(hi["weekend"].get(str(h), 0.04))
        return table
    return {k: round(0.03 + (m - 1.0) * 0.22, 3) for k, m in _default_traffic().items()}


def _default_delay_prob() -> Dict[Tuple[str, int], float]:
    """Toplu taşıma sefer rötar olasılığı (hacim + olay riski)."""
    hd = _IZUM.get("hourly_transit_delay_prob")
    if hd and "weekday" in hd and "weekend" in hd:
        table: Dict[Tuple[str, int], float] = {}
        for h in range(24):
            table[(WEEKDAY, h)] = float(hd["weekday"].get(str(h), 0.08))
            table[(WEEKEND, h)] = float(hd["weekend"].get(str(h), 0.06))
        return table
    return {k: round(0.08 + (m - 1.0) * 0.18, 3) for k, m in _default_traffic().items()}


def _hotspot_scale(edge: dict) -> float:
    lat, lon = edge.get("mid_lat"), edge.get("mid_lon")
    if lat is None or lon is None:
        return 1.0
    for la0, la1, lo0, lo1, scale in IZMIR_HOTSPOTS:
        if la0 <= lat <= la1 and lo0 <= lon <= lo1:
            return scale
    return 1.0


def _match_izum_incident_artery(edge: dict) -> Optional[dict]:
    """Kenarın cadde adını İZUM'un 39 ana arter kaza/olay riski profiliyle eşleştirir."""
    if not _IZUM_INCIDENT_ARTERIES:
        return None
    rkey = edge.get("road_key")
    if rkey is None:
        rkey = normalize_road_key(edge.get("name", ""))
    if not rkey:
        return None
    if rkey in _IZUM_INCIDENT_ARTERIES:
        return _IZUM_INCIDENT_ARTERIES[rkey]
    for k, info in _IZUM_INCIDENT_ARTERIES.items():
        if len(k) >= 5 and k in rkey:
            return info
    return None


@dataclass
class DelayMatrix:
    """İZBB İZUM + canlı HERE/TomTom + hava durumu hibrit gecikme modeli."""
    traffic: Dict[Tuple[str, int], float] = field(default_factory=_default_traffic)
    incident_prob: Dict[Tuple[str, int], float] = field(default_factory=_default_incident_prob)
    delay_prob: Dict[Tuple[str, int], float] = field(default_factory=_default_delay_prob)
    day_type: str = WEEKDAY
    weather: str = "clear"
    live_overlay: Optional[TrafficOverlay] = None
    source_label: str = DEFAULT_EMPIRICAL_LABEL

    @classmethod
    def for_query(cls, day_type: str = WEEKDAY, hour: float = 8.0,
                  weather: str = "clear", allow_live: bool = True) -> "DelayMatrix":
        """Sorgu için taze canlı veri, tarihsel snapshot veya İZUM profilini hazırlar."""
        norm_day = WEEKDAY if day_type == WEEKDAY else WEEKEND
        overlay, label = get_traffic_overlay(norm_day, int(hour), allow_live_fetch=allow_live)
        return cls(day_type=norm_day, weather=weather, live_overlay=overlay, source_label=label)

    def _key(self, time_min: float) -> Tuple[str, int]:
        return (self.day_type, int(time_min // 60) % 24)

    def eshot_relative_multiplier(self, time_min: float) -> float:
        """ESHOT araç içi göreli trafik çarpanı: (baz_m(t) / açık_hava_günlük_ort) * hava_katsayısı.

        Hava etkisi günlük ortalamaya bölünmeden ayrı uygulanır; böylece yağmur/fırtına
        2,5 üst sınırıyla sadeleşip otobüsü hızlandırmaz (açık < yağmur < fırtına korunur).
        """
        base_t = self.traffic[self._key(time_min)]
        mean_base = sum(self.traffic[(self.day_type, h)] for h in range(24)) / 24.0
        w_traffic, _ = WEATHER_FACTORS.get(self.weather, (1.0, 1.0))
        return (base_t / (mean_base if mean_base > 0 else 1.0)) * w_traffic

    def traffic_multiplier(self, time_min: float, edge: dict) -> float:
        """Trafik hız çarpanı (1.0 - 2.5): hız/sayım verisinden gelir (kaza sayısı kullanılmaz).

        Hava burada değil, ajanda `weather_traffic_factor` ile (sınırdan sonra) uygulanır.
        """

        if self.live_overlay is not None:
            hit = self.live_overlay.lookup(edge.get("mid_lat"), edge.get("mid_lon"))
            if hit is not None:
                return clamp_traffic_multiplier(hit[0])

        base = self.traffic[self._key(time_min)]
        hw = str(edge.get("highway", ""))
        road_scale = ROAD_CLASS_SCALE.get(hw, 1.0)
        lanes = int(edge.get("lanes", 1) or 1)
        lane_factor = 0.88 if lanes >= 3 else (0.95 if lanes == 2 else 1.0)
        zone_scale = _hotspot_scale(edge) if (base > 1.15 and hw != "motorway") else 1.0
        extra = (base - 1.0) * road_scale * lane_factor * zone_scale * edge.get("traffic_scale", 1.0)
        return clamp_traffic_multiplier(1.0 + extra)

    def heavy_traffic_probability(self, time_min: float, edge: dict, mult: float) -> float:
        """Olay/kaza kaynaklı ağır sıkışıklık olasılığı p_heavy (0.05 - 0.88)."""
        _, w_delay = WEATHER_FACTORS.get(self.weather, (1.0, 1.0))
        if self.live_overlay is not None:
            hit = self.live_overlay.lookup(edge.get("mid_lat"), edge.get("mid_lon"))
            if hit is not None:
                return min(0.88, max(0.05, hit[1] * w_delay))

        # Baz sıkışıklık olasılığı + İZUM saatlik ve cadde bazlı kaza/arıza riski
        p_cong = max(0.0, (mult - 1.0) / 1.5)
        p_inc = self.incident_prob[self._key(time_min)]
        p = 0.65 * p_cong + 0.35 * p_inc
        art = _match_izum_incident_artery(edge)
        if art and mult > 1.10:
            p += art["extra_heavy_prob"]
        if self.weather != "clear":
            p *= 1.15
        return min(0.88, max(0.05, p))

    def delay_probability(self, time_min: float, edge: dict) -> float:
        """Toplu taşıma sefer rötar olasılığı."""
        base = self.delay_prob[self._key(time_min)]
        _, w_delay = WEATHER_FACTORS.get(self.weather, (1.0, 1.0))
        scale = edge.get("delay_risk", 0.15) / 0.15
        return min(0.9, base * scale * w_delay)

    def agent_functions(self) -> Tuple[Callable, Callable]:
        """Geriye dönük uyumlu (traffic_fn, delay_fn) çifti."""
        return self.traffic_multiplier, self.delay_probability

    def agent_functions_full(self) -> Tuple[Callable, Callable, Callable]:
        """(traffic_fn, delay_fn, heavy_prob_fn) üçlüsü."""
        return self.traffic_multiplier, self.delay_probability, self.heavy_traffic_probability
