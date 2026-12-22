"""İzmir Büyükşehir Belediyesi (İZUM) resmi açık veri setlerinden MDP trafik ve olay riski profili çıkarır.

Veri setleri (acikveri.bizizmir.com — toplam 72.967 kayıtlık birleşik veri tabanı):
  1) Ana Arterler Günlük Hız ve Süre Verileri (izbb-hiz-sure-verileri.xlsx)  -> HIZ / SÜRE ÇARPANLARI
  2) İzmir İli Araç Sayım Verileri (izbb-izum-anaarter-arac-sayim-guncel.xlsx) -> SAATLİK HACİM & HAFTA SONU ORANI
  3) İzmir İli Arızalı, Kazalı Araç Verileri (izbb-kaza-ariza-verileri.xlsx)  -> YALNIZCA OLAY / KAZA RİSKİ (p_heavy)

Önemli metodoloji kuralı:
  * Trafik yoğunluk çarpanı (`hourly_traffic`) kaza sayılarından DEĞİL, doğrudan ölçülen hız düşümü
    (`hiz_sure.xlsx`) ve kamera araç sayımı (`arac_sayim.xlsx`) verilerinden türetilir.
  * Kaza ve arıza kayıtları (`kaza_ariza.xlsx`) yalnızca olay kaynaklı gecikme/kuyruk olasılığını
    (`hourly_incident_prob`, `artery_incident_risk`) kalibre etmek için kullanılır.

Çıktı:
  data/izum_calibrated_profile.json
  UYARI: Bu betik yeniden çalıştırılırsa `hourly_traffic.weekday` içindeki
  TomTom Traffic Index İzmir 2025 (06:00-20:00) saatlik çarpanlarının üzerine
  İZUM kalibrasyonu yazılır.

Kullanım:
  python scripts/calibrate_izum.py
"""
from __future__ import annotations

import json
import os
import re
import unicodedata
import urllib.request
from typing import Dict

import numpy as np
import pandas as pd

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
IZUM_DIR = os.path.join(ROOT, "data", "izum")
OUT_JSON = os.path.join(ROOT, "data", "izum_calibrated_profile.json")

URLS = {
    "hiz_sure.xlsx": "https://acikveri.bizizmir.com/dataset/d1d8be3e-d83c-4f79-9fd1-46652a5b418c/resource/a3bd880f-dfc6-4f65-bbfd-5fcc998268c3/download/izbb-hiz-sure-verileri.xlsx",
    "arac_sayim.xlsx": "https://acikveri.bizizmir.com/dataset/7c914c70-d2e7-4d03-b937-8b531134588a/resource/25866cc4-298a-4ee7-bfd3-719ea7f530b2/download/izbb-izum-anaarter-arac-sayim-guncel.xlsx",
    "kaza_ariza.xlsx": "https://acikveri.bizizmir.com/dataset/7373e9b2-bdbe-4957-b980-b81329974bb2/resource/e4832801-ccfe-4e29-8a14-5c7d63545984/download/izbb-kaza-ariza-verileri.xlsx",
}

KNOWN_ALIASES = {
    "caherdudayev": "cahardudayev",
    "havalimanisosesi": "akcay",
}

# Ölçüm penceresi dışındaki saatler için literatür tabanlı baz günlük profil (0..1 arası göreli talep)
# Ölçülen saatler (07, 08, 09, 17, 18, 19) doğrudan arac_sayim.xlsx + hiz_sure.xlsx verisiyle ezilir.
_DIURNAL_FALLBACK_WD = {
    0: 0.05, 1: 0.03, 2: 0.02, 3: 0.00, 4: 0.00, 5: 0.04, 6: 0.25,
    10: 0.45, 11: 0.40, 12: 0.44, 13: 0.44, 14: 0.48, 15: 0.58, 16: 0.78,
    20: 0.38, 21: 0.22, 22: 0.14, 23: 0.09,
}
_DIURNAL_FALLBACK_WE = {
    0: 0.06, 1: 0.04, 2: 0.02, 3: 0.00, 4: 0.00, 5: 0.02, 6: 0.06,
    7: 0.10, 9: 0.24, 10: 0.34, 11: 0.42, 12: 0.52, 13: 0.58, 14: 0.60,
    15: 0.60, 16: 0.56, 17: 0.52, 19: 0.42, 20: 0.32, 21: 0.22, 22: 0.14, 23: 0.10,
}


def norm_road_name(name: str) -> str:
    """OSM ve İZUM cadde adlarını eşleştirmek için boşluk/Türkçe karakter normalize eder."""
    s = str(name).lower()
    tr = str.maketrans("çğıöşüâîû", "cgiosuaiu")
    s = unicodedata.normalize("NFKC", s).translate(tr)
    for word in ("caddesi", "cad.", "bulvari", "blv.", "sokagi", "sokak", "sk.", "yanyolu", "yanyol"):
        s = s.replace(word, "")
    return re.sub(r"[^a-z0-9]", "", s)


def ensure_downloads() -> None:
    os.makedirs(IZUM_DIR, exist_ok=True)
    for fn, url in URLS.items():
        path = os.path.join(IZUM_DIR, fn)
        if not os.path.exists(path):
            print(f"İndiriliyor: {fn}...", flush=True)
            urllib.request.urlretrieve(url, path)


def build_profile() -> dict:
    ensure_downloads()

    # ------------------------------------------------------------------
    # 1) HIZ & SÜRE VERİSİ (Gerçek trafik yavaşlama çarpanları)
    # ------------------------------------------------------------------
    hs = pd.read_excel(os.path.join(IZUM_DIR, "hiz_sure.xlsx"))
    hs["HIZ"] = pd.to_numeric(hs["HIZ"], errors="coerce")
    hs["SURE"] = pd.to_numeric(hs["SURE"], errors="coerce")
    hs = hs[(hs["HIZ"] >= 3) & (hs["HIZ"] <= 130)].copy()
    hs["corridor"] = hs["BASLAMA"].astype(str).str.strip() + " -> " + hs["BITIS"].astype(str).str.strip()
    hs["h"] = pd.to_numeric(hs["SAAT"].astype(str).str.slice(0, 2), errors="coerce")

    corridor_stats = {}
    ratios_peak = []
    ratios_heavy = []
    speed_mult_by_hour: Dict[int, list] = {}
    for corr, g in hs.groupby("corridor"):
        if len(g) < 50:
            continue
        v_free = float(g["HIZ"].quantile(0.95))
        v_med = float(g["HIZ"].median())
        v_p20 = float(g["HIZ"].quantile(0.20))
        mult_med = round(max(1.05, min(2.5, v_free / max(v_med, 5.0))), 3)
        mult_heavy = round(max(1.15, min(2.5, v_free / max(v_p20, 5.0))), 3)
        ratios_peak.append(mult_med)
        ratios_heavy.append(mult_heavy)
        corridor_stats[corr] = {
            "samples": int(len(g)),
            "free_kph_p95": round(v_free, 1),
            "median_kph": round(v_med, 1),
            "heavy_kph_p20": round(v_p20, 1),
            "measured_peak_multiplier": mult_med,
            "measured_heavy_multiplier": mult_heavy,
        }
        for hr, gh in g.groupby("h"):
            if pd.notna(hr) and len(gh) >= 30:
                speed_mult_by_hour.setdefault(int(hr), []).append(v_free / max(float(gh["HIZ"].median()), 5.0))

    emp_peak_mult = float(np.clip(0.55 * np.mean(ratios_peak) + 0.45 * np.mean(ratios_heavy), 1.75, 2.25))

    # ------------------------------------------------------------------
    # 2) ARAÇ SAYIM VERİSİ (Hacim bazlı saatlik ve hafta sonu oranı)
    # ------------------------------------------------------------------
    ar = pd.read_excel(os.path.join(IZUM_DIR, "arac_sayim.xlsx"))
    ar["ARAC_SAYISI"] = pd.to_numeric(ar["ARAC_SAYISI"], errors="coerce")
    ar["dt"] = pd.to_datetime(ar["TARIH"], errors="coerce")
    ar = ar.dropna(subset=["ARAC_SAYISI", "dt"])
    ar["is_we"] = ar["dt"].dt.dayofweek >= 5
    ar["h"] = pd.to_numeric(ar["BASLAMA"].astype(str).str.extract(r"^(\d{1,2})")[0], errors="coerce")

    wd_mean = float(ar.loc[~ar["is_we"], "ARAC_SAYISI"].mean())
    we_mean = float(ar.loc[ar["is_we"], "ARAC_SAYISI"].mean())
    weekend_volume_ratio = round(we_mean / max(wd_mean, 1.0), 3)

    wd_vol_by_h = ar[~ar["is_we"]].groupby("h")["ARAC_SAYISI"].mean().to_dict()
    we_vol_by_h = ar[ar["is_we"]].groupby("h")["ARAC_SAYISI"].mean().to_dict()
    max_vol = max(wd_vol_by_h.values()) if wd_vol_by_h else 1.0

    # Saatlik trafik çarpanlarını YALNIZCA hız/süre + araç sayımı (+ ölçülmemiş saatlerde enterpolasyon) ile kur
    hourly_weekday: Dict[str, float] = {}
    hourly_weekend: Dict[str, float] = {}
    measured_wd_hours = sorted(int(h) for h in wd_vol_by_h if pd.notna(h))
    measured_we_hours = sorted(int(h) for h in we_vol_by_h if pd.notna(h))

    for h in range(24):
        if h in wd_vol_by_h:
            rel_wd = float(np.clip(wd_vol_by_h[h] / max_vol, 0.0, 1.0))
        else:
            rel_wd = _DIURNAL_FALLBACK_WD.get(h, 0.35)

        m_wd = 1.0 + rel_wd * (emp_peak_mult - 1.0)
        # Hız verisinde doğrudan ölçülen saatlerde (08, 09, 19) gerçek hız oranıyla harmanla
        if h in speed_mult_by_hour:
            m_speed = float(np.mean(speed_mult_by_hour[h]))
            m_wd = 0.55 * m_wd + 0.45 * max(1.0, min(2.3, m_speed))
        hourly_weekday[str(h)] = round(min(2.15, max(1.0, m_wd)), 3)

        if h in we_vol_by_h:
            rel_we = float(np.clip(we_vol_by_h[h] / max_vol, 0.0, 1.0))
        else:
            rel_we = _DIURNAL_FALLBACK_WE.get(h, 0.25) * min(1.0, weekend_volume_ratio * 2.0)
        m_we = 1.0 + rel_we * (emp_peak_mult - 1.0)
        hourly_weekend[str(h)] = round(min(1.85, max(1.0, m_we)), 3)

    # ------------------------------------------------------------------
    # 3) KAZA & ARIZA VERİSİ (Yalnızca olay kaynaklı gecikme / risk olasılığı)
    # ------------------------------------------------------------------
    ka = pd.read_excel(os.path.join(IZUM_DIR, "kaza_ariza.xlsx"))
    ka["dt"] = pd.to_datetime(ka["TARIH"], errors="coerce")
    ka["is_we"] = ka["dt"].dt.dayofweek >= 5
    ka["h"] = pd.to_numeric(ka["KAZA_ZAMANI"].astype(str).str.extract(r"^(\d{1,2})")[0], errors="coerce")
    ka_valid = ka[ka["h"].between(0, 23)].copy()
    ka_valid["h"] = ka_valid["h"].astype(int)

    t1 = pd.to_timedelta(ka_valid["KAZA_ZAMANI"].astype(str), errors="coerce")
    t2 = pd.to_timedelta(ka_valid["MUDAHALE_ZAMANI"].astype(str), errors="coerce")
    clear_min = (t2 - t1).dt.total_seconds() / 60.0
    clear_min = clear_min[(clear_min > 0) & (clear_min <= 180)]
    median_clearance_min = round(float(clear_min.median()), 1) if len(clear_min) else 18.0

    wd_inc = ka_valid[~ka_valid["is_we"]].groupby("h").size().reindex(range(24), fill_value=40).astype(float) / 5.0
    we_inc = ka_valid[ka_valid["is_we"]].groupby("h").size().reindex(range(24), fill_value=25).astype(float) / 2.0
    min_inc = float(min(wd_inc.min(), we_inc.min()))
    max_inc = float(wd_inc.max())

    hourly_inc_wd: Dict[str, float] = {}
    hourly_inc_we: Dict[str, float] = {}
    hourly_delay_wd: Dict[str, float] = {}
    hourly_delay_we: Dict[str, float] = {}
    for h in range(24):
        n_wd = float(np.clip((wd_inc.loc[h] - min_inc) / max(max_inc - min_inc, 1.0), 0.0, 1.0))
        n_we = float(np.clip((we_inc.loc[h] - min_inc) / max(max_inc - min_inc, 1.0), 0.0, 1.0))
        # Olay kaynaklı ek ağır trafik olasılığı (0.02 .. 0.25)
        hourly_inc_wd[str(h)] = round(0.02 + n_wd * 0.23, 3)
        hourly_inc_we[str(h)] = round(0.02 + n_we * 0.16, 3)
        # Toplu taşıma rötar olasılığı: trafik hacmi + olay riski birleşimi
        m_ratio_wd = (hourly_weekday[str(h)] - 1.0) / max(emp_peak_mult - 1.0, 0.5)
        m_ratio_we = (hourly_weekend[str(h)] - 1.0) / max(emp_peak_mult - 1.0, 0.5)
        hourly_delay_wd[str(h)] = round(0.06 + 0.16 * np.clip(m_ratio_wd, 0, 1) + 0.08 * n_wd, 3)
        hourly_delay_we[str(h)] = round(0.05 + 0.12 * np.clip(m_ratio_we, 0, 1) + 0.06 * n_we, 3)

    # Cadde bazlı olay/kaza riski (yalnızca p_heavy için; hız çarpanına doğrudan proxy yapılmaz)
    cadde_counts = ka["CADDE"].dropna().astype(str).str.strip().value_counts()
    top_max = float(cadde_counts.iloc[0]) if len(cadde_counts) else 1.0
    artery_incident_risk: Dict[str, dict] = {}
    for cad, cnt in cadde_counts.items():
        if cnt < 25:
            continue
        key = norm_road_name(cad)
        if not key or len(key) < 3:
            continue
        key = KNOWN_ALIASES.get(key, key)
        intensity = float(np.log1p(cnt) / np.log1p(top_max))
        extra_p = round(0.02 + 0.20 * intensity, 3)
        if key not in artery_incident_risk or cnt > artery_incident_risk[key]["incidents"]:
            artery_incident_risk[key] = {
                "cadde": cad,
                "incidents": int(cnt),
                "extra_heavy_prob": extra_p,
            }

    profile = {
        "source": "İzmir Büyükşehir Belediyesi (İZUM) Resmi Açık Veri Setleri (acikveri.bizizmir.com)",
        "methodology": (
            "Saatlik trafik hız çarpanları hız/süre (19.003) ve kamera araç sayımı (28.484) "
            "verilerinden türetilmiştir; kaza/arıza kayıtları (25.480) hız proxy'si olarak DEĞİL, "
            "yalnızca olay kaynaklı ağır gecikme olasılığı (p_heavy) için kullanılmıştır."
        ),
        "records_analyzed": {
            "hiz_sure": int(len(hs)),
            "arac_sayim": int(len(ar)),
            "kaza_ariza": int(len(ka)),
            "total": int(len(hs) + len(ar) + len(ka)),
        },
        "date_range": {
            "hiz_sure_max": str(pd.to_datetime(hs["TARIH"], errors="coerce").max().date()),
            "arac_sayim_max": str(ar["dt"].max().date()),
            "kaza_ariza_max": str(ka["dt"].dropna().max().date()),
        },
        "measured_hours": {
            "speed_hours": sorted(speed_mult_by_hour.keys()),
            "volume_weekday_hours": measured_wd_hours,
            "volume_weekend_hours": measured_we_hours,
        },
        "empirical_summary": {
            "measured_artery_peak_multiplier": round(emp_peak_mult, 3),
            "weekend_to_weekday_volume_ratio": weekend_volume_ratio,
            "median_incident_clearance_min": median_clearance_min,
        },
        "corridors": corridor_stats,
        "hourly_traffic": {
            "weekday": hourly_weekday,
            "weekend": hourly_weekend,
        },
        "hourly_incident_prob": {
            "weekday": hourly_inc_wd,
            "weekend": hourly_inc_we,
        },
        "hourly_transit_delay_prob": {
            "weekday": hourly_delay_wd,
            "weekend": hourly_delay_we,
        },
        "artery_incident_risk": artery_incident_risk,
    }

    with open(OUT_JSON, "w", encoding="utf-8") as f:
        json.dump(profile, f, ensure_ascii=False, indent=2)
    print(f"Kaydedildi: {OUT_JSON} ({profile['records_analyzed']['total']} kayıt: "
          f"{len(hs)} hız/süre + {len(ar)} araç sayımı + {len(ka)} kaza/arıza)")
    return profile


if __name__ == "__main__":
    p = build_profile()
    print("Özet:", json.dumps(p["empirical_summary"], ensure_ascii=False))
    print("Hafta içi saatlik trafik (hız+sayım, 07-19):",
          {k: p["hourly_traffic"]["weekday"][str(k)] for k in range(7, 20)})
    print("Hafta içi saatlik olay riski (kaza, 07-19):",
          {k: p["hourly_incident_prob"]["weekday"][str(k)] for k in range(7, 20)})
    print("Olay riski kalibre edilen ana arter sayısı:", len(p["artery_incident_risk"]))
