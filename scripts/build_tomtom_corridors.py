"""TomTom Routing API (tarihsel trafik) ile İzmir koridor bazlı saatlik trafik veri tabanı üretir.

TomTom Routing API (`calculateRoute`) üzerinde gelecek bir hafta içi (Çarşamba) ve hafta sonu
(Cumartesi) tarihi için `departAt`, `traffic=true` ve `computeTravelTimeFor=all` parametreleriyle
İzmir'in 20 ana ulaşım koridorunun gerçek tarihsel trafik çarpanlarını
(`historicTrafficTravelTimeInSeconds / noTrafficTravelTimeInSeconds`) çeker.

Çıktılar:
  1. `data/traffic_snapshots/{weekday|weekend}_{HH}.json` — Her saat için koridor koordinatlarına
     eşlenmiş tarihsel trafik noktaları (`tier="historical"`, canlı trafik değildir).
  2. `data/izum_calibrated_profile.json` — `hourly_traffic` tablosu 20 koridorun saatlik
     medyanıyla güncellenir (eski İZUM değerleri `hourly_traffic_izum_backup` altında korunur).

Kullanım:
  .env içine `TT_KEY=...` (veya ortam değişkeni `$env:TT_KEY=...`) tanımlayıp:
      python scripts/build_tomtom_corridors.py
"""
from __future__ import annotations

from datetime import datetime, timedelta, timezone
from email.utils import parsedate_to_datetime
import json
import math
import os
from statistics import median
import ssl
import sys
import time
import urllib.parse
import urllib.request
from typing import Dict, List, Tuple

try:
    import certifi
    _SSL_CTX = ssl.create_default_context(cafile=certifi.where())
except ImportError:
    _SSL_CTX = ssl.create_default_context()

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, ROOT)

from core.live_traffic import SNAPSHOT_DIR, _load_dotenv, snapshot_path

PROFILE_PATH = os.path.join(ROOT, "data", "izum_calibrated_profile.json")

# DEÜ Tınaztepe'ye tüm İzmir'den gelen 20 ana karayolu koridoru:
# (ad, başlangıç_lat, başlangıç_lon, bitiş_lat, bitiş_lon)
CORRIDORS: Tuple[Tuple[str, float, float, float, float], ...] = (
    # Güney / Görece / Gaziemir / Akçay Cd. -> Çevreyolu & Buca
    ("Gorece_Gaziemir_Akcay",     38.2875, 27.1352, 38.3340, 27.1370),
    ("Gaziemir_Cevreyolu_Ust",    38.3340, 27.1370, 38.3688, 27.2135),
    ("Gaziemir_Yesillik_Sirinyer",38.3340, 27.1370, 38.3903, 27.1488),
    ("Gaziemir_Gediz_Hukuk",      38.3380, 27.1460, 38.3718, 27.1930),
    # Buca içi ana arterler -> Hukuk & Üst kapı
    ("Sirinyer_Dogus_Hukuk",      38.3903, 27.1488, 38.3718, 27.1930),
    ("BucaBld_Adatepe_Hukuk",     38.3905, 27.1632, 38.3718, 27.1930),
    ("Evka1_Hukuk",               38.3990, 27.1979, 38.3718, 27.1930),
    ("Goksu_Kozagac_Hukuk",       38.3663, 27.1527, 38.3718, 27.1930),
    ("BucaKoop_Ust",              38.3678, 27.1875, 38.3688, 27.2135),
    # Konak / Üçyol / Kemer / Yeşildere
    ("Konak_Yesildere_Sirinyer",  38.4189, 27.1287, 38.3903, 27.1488),
    ("Ucyol_Yesillik_Sirinyer",   38.4058, 27.1211, 38.3903, 27.1488),
    ("Kemer_Yesildere_Sirinyer",  38.4216, 27.1567, 38.3903, 27.1488),
    ("Kemer_Ankara_Cevreyolu",    38.4216, 27.1567, 38.4315, 27.2245),
    # Batı / Balçova / Sahil -> Çevreyolu
    ("Balcova_Cevreyolu_Buca",    38.3900, 27.0550, 38.3520, 27.1820),
    ("Konak_Sahil_Uckuyular",     38.4189, 27.1287, 38.4025, 27.0725),
    # Kuzey / Karşıyaka / Altınyol / Bayraklı / Bornova -> Çevreyolu -> Üst
    ("Karsiyaka_Altinyol_Bayrakli",38.4592, 27.1100, 38.4580, 27.1750),
    ("Bayrakli_Bornova_Cevreyolu", 38.4580, 27.1750, 38.4525, 27.2240),
    ("Halkapinar_Ankara_Bornova",  38.4330, 27.1693, 38.4525, 27.2150),
    ("Bornova_Cevreyolu_Ust",      38.4660, 27.2150, 38.3688, 27.2135),
    ("Cevreyolu_Isikkent_Ust",     38.4315, 27.2245, 38.3688, 27.2135),
)

WEEKDAY_FULL_HOURS = list(range(6, 24))           # 06..23: tüm 20 koridor (360 istek)
WEEKDAY_NIGHT_HOURS = list(range(0, 6))           # 00..05: 5 temsili koridor (30 istek)
WEEKEND_SAMPLED_HOURS = [8, 10, 12, 14, 16, 18, 20, 22]  # 8 saat × 20 koridor (160 istek)
NIGHT_INDICES = (0, 1, 4, 9, 18)


def _get_key() -> str:
    val = os.environ.get("TT_KEY", "").strip()
    if val:
        return val
    return _load_dotenv().get("TT_KEY", "").strip()


def _detect_future_dates(api_key: str) -> Dict[str, str]:
    """TomTom sunucu saatine göre en az 14 gün sonraki tatil olmayan Çarşamba ve Cumartesi."""
    test_url = (
        "https://api.tomtom.com/routing/1/calculateRoute/"
        f"38.3903,27.1488:38.3718,27.1930/json?key={urllib.parse.quote(api_key)}"
    )
    req = urllib.request.Request(test_url, headers={"User-Agent": "tinaztepe-routing-agent/1.0"})
    with urllib.request.urlopen(req, timeout=20, context=_SSL_CTX) as resp:
        date_hdr = resp.headers.get("Date")
    if date_hdr:
        now = parsedate_to_datetime(date_hdr).astimezone(timezone(timedelta(hours=3)))
    else:
        now = datetime.now(timezone(timedelta(hours=3)))
    base = (now + timedelta(days=21)).date()
    # Ocak 1 veya resmi tatilden uzak bir Çarşamba (weekday == 2) seç
    while base.weekday() != 2 or (base.month == 1 and base.day <= 3):
        base += timedelta(days=1)
    sat = base + timedelta(days=3)
    return {"weekday": base.isoformat(), "weekend": sat.isoformat()}


def _query_corridor(api_key: str, la1: float, lo1: float, la2: float, lo2: float,
                    depart_iso: str, retries: int = 2) -> Tuple[float, float, List[Tuple[float, float]]]:
    """TomTom Routing API'den (historic/free çarpanı, ağır olasılık, seyreltilmiş GPS noktaları)."""
    query = urllib.parse.urlencode({
        "key": api_key,
        "departAt": depart_iso,
        "traffic": "true",
        "computeTravelTimeFor": "all",
        "travelMode": "car",
    })
    url = (
        f"https://api.tomtom.com/routing/1/calculateRoute/"
        f"{la1},{lo1}:{la2},{lo2}/json?{query}"
    )
    last_err = None
    for attempt in range(retries + 1):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "tinaztepe-routing-agent/1.0"})
            with urllib.request.urlopen(req, timeout=25, context=_SSL_CTX) as resp:
                data = json.loads(resp.read().decode("utf-8"))
            route = data["routes"][0]
            s = route["summary"]
            free_s = float(s.get("noTrafficTravelTimeInSeconds") or 0.0)
            hist_s = float(s.get("historicTrafficTravelTimeInSeconds") or s.get("travelTimeInSeconds") or 0.0)
            if free_s <= 1.0 or hist_s <= 1.0:
                return 1.0, 0.05, []
            mult = max(1.0, min(2.5, hist_s / free_s))
            hprob = max(0.05, min(0.85, (mult - 1.0) / 1.5))

            # Rota geometrisini ~150 m aralıkla örnekle
            raw_pts = route["legs"][0].get("points", ())
            sampled: List[Tuple[float, float]] = []
            prev_la = prev_lo = None
            for p in raw_pts:
                la, lo = float(p["latitude"]), float(p["longitude"])
                if prev_la is None or math.hypot((la - prev_la) * 110_540.0, (lo - prev_lo) * 87_000.0) >= 150.0:
                    sampled.append((round(la, 5), round(lo, 5)))
                    prev_la, prev_lo = la, lo
            if raw_pts:
                last_p = (round(float(raw_pts[-1]["latitude"]), 5), round(float(raw_pts[-1]["longitude"]), 5))
                if not sampled or sampled[-1] != last_p:
                    sampled.append(last_p)
            return round(mult, 3), round(hprob, 3), sampled
        except Exception as e:
            last_err = e
            time.sleep(1.0 * (attempt + 1))
    raise RuntimeError(f"TomTom sorgusu başarısız ({la1},{lo1}->{la2},{lo2}): {last_err}")


def _save_historical_snapshot(day_type: str, hour: int, points: List[Tuple[float, float, float, float]],
                              depart_date: str, corridor_mults: Dict[str, float]) -> str:
    os.makedirs(SNAPSHOT_DIR, exist_ok=True)
    path = snapshot_path(day_type, hour)
    payload = {
        "provider": "TomTom Routing (Tarihsel Koridor Trafiği)",
        "tier": "historical",
        "day_type": day_type,
        "hour": int(hour) % 24,
        "reference_date": depart_date,
        "captured_at": datetime.now().isoformat(timespec="seconds"),
        "corridors": corridor_mults,
        "count": len(points),
        "points": points,
    }
    with open(path, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False)
    return path


def main() -> None:
    api_key = _get_key()
    if not api_key:
        raise SystemExit("HATA: TT_KEY bulunamadı (.env dosyasına TT_KEY=... yazın).")

    dates = _detect_future_dates(api_key)
    print(f"TomTom referans tarihleri: {dates}", flush=True)

    hourly_table: Dict[str, Dict[str, float]] = {"weekday": {}, "weekend": {}}
    corridor_summary: Dict[str, Dict[str, Dict[str, float]]] = {"weekday": {}, "weekend": {}}

    # 1) Hafta içi 06..23 (tüm 20 koridor) + 00..05 (5 koridor)
    for hour in range(24):
        depart_iso = f"{dates['weekday']}T{hour:02d}:30:00+03:00" if hour in (8, 17) else f"{dates['weekday']}T{hour:02d}:00:00+03:00"
        idxs = range(len(CORRIDORS)) if hour in WEEKDAY_FULL_HOURS else NIGHT_INDICES
        pts: List[Tuple[float, float, float, float]] = []
        mults: Dict[str, float] = {}
        for idx in idxs:
            cname, la1, lo1, la2, lo2 = CORRIDORS[idx]
            mult, hprob, coords = _query_corridor(api_key, la1, lo1, la2, lo2, depart_iso)
            mults[cname] = mult
            for la, lo in coords:
                pts.append((la, lo, mult, hprob))
            time.sleep(0.22)
        med = round(max(1.0, median(mults.values())), 3)
        hourly_table["weekday"][str(hour)] = med
        corridor_summary["weekday"][str(hour)] = mults
        if hour in WEEKDAY_FULL_HOURS:
            _save_historical_snapshot("weekday", hour, pts, dates["weekday"], mults)
        print(f"[weekday {hour:02d}:00] medyan={med:.3f} | max={max(mults.values()):.3f} | "
              f"Görece={mults.get('Gorece_Gaziemir_Akcay', '-')} | "
              f"GaziemirÇevr={mults.get('Gaziemir_Cevreyolu_Ust', '-')} | "
              f"pts={len(pts)}", flush=True)

    # 2) Hafta sonu seçili saatler (20 koridor), ara saatler doğrusal doldurulur
    we_known: Dict[int, float] = {}
    for hour in WEEKEND_SAMPLED_HOURS:
        depart_iso = f"{dates['weekend']}T{hour:02d}:00:00+03:00"
        pts = []
        mults = {}
        for cname, la1, lo1, la2, lo2 in CORRIDORS:
            mult, hprob, coords = _query_corridor(api_key, la1, lo1, la2, lo2, depart_iso)
            mults[cname] = mult
            for la, lo in coords:
                pts.append((la, lo, mult, hprob))
            time.sleep(0.22)
        med = round(max(1.0, median(mults.values())), 3)
        we_known[hour] = med
        corridor_summary["weekend"][str(hour)] = mults
        _save_historical_snapshot("weekend", hour, pts, dates["weekend"], mults)
        print(f"[weekend {hour:02d}:00] medyan={med:.3f} | max={max(mults.values()):.3f} | pts={len(pts)}", flush=True)

    for h in range(24):
        if h in we_known:
            hourly_table["weekend"][str(h)] = we_known[h]
        elif h < WEEKEND_SAMPLED_HOURS[0] or h > WEEKEND_SAMPLED_HOURS[-1]:
            hourly_table["weekend"][str(h)] = 1.03
        else:
            lo_h = max(x for x in WEEKEND_SAMPLED_HOURS if x < h)
            hi_h = min(x for x in WEEKEND_SAMPLED_HOURS if x > h)
            frac = (h - lo_h) / (hi_h - lo_h)
            hourly_table["weekend"][str(h)] = round(we_known[lo_h] + frac * (we_known[hi_h] - we_known[lo_h]), 3)

    # 3) Profili güncelle (eski İZUM yedeklerini koruyarak)
    with open(PROFILE_PATH, encoding="utf-8") as f:
        profile = json.load(f)
    profile["hourly_traffic"] = hourly_table
    profile["hourly_traffic_weekday_source"] = {
        "name": "TomTom Routing API Tarihsel Trafik (20 İzmir koridoru saatlik medyan + koridor snapshot'ları; canlı trafik değildir)",
        "url": "https://developer.tomtom.com/routing-api/documentation/routing/calculate-route",
        "reference_dates": dates,
        "corridor_count": len(CORRIDORS),
        "warning": "scripts/calibrate_izum.py yeniden çalıştırılırsa bu değerlerin üzerine İZUM kalibrasyonu yazılır.",
    }
    profile["tomtom_corridor_hourly"] = {
        "weekday_08": corridor_summary["weekday"].get("8", {}),
        "weekday_10": corridor_summary["weekday"].get("10", {}),
        "weekday_13": corridor_summary["weekday"].get("13", {}),
        "weekday_17": corridor_summary["weekday"].get("17", {}),
        "weekday_18": corridor_summary["weekday"].get("18", {}),
    }
    with open(PROFILE_PATH, "w", encoding="utf-8") as f:
        json.dump(profile, f, ensure_ascii=False, indent=2)
    print(f"Güncellendi: {PROFILE_PATH} ve {SNAPSHOT_DIR}", flush=True)


if __name__ == "__main__":
    main()
