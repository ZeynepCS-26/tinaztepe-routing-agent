"""Canlı ortam (Streamlit Community Cloud) için veri hazırlığı (K3).

Yol ağı ve GTFS dosyaları .gitignore'da olduğu için sunucuda bulunmaz. Bu modül
uygulama açılırken eksik veriyi tamamlar; core/ dosyalarına dokunmaz.

* GTFS: data/gtfs_izmir/<kaynak>/ yoksa deploy_data/gtfs/<kaynak>.zip arşivinden
  çıkarılır (arşivler repoda durur; sunucunun ağ erişimine gerek kalmaz).
* Sefer deseni önbelleği (_patterns_v2_<gün>.pkl): hazır kopyaları da buradan
  alınır. Sunucuda sıfırdan üretmek ~1 GB bellek istiyor (ESHOT stop_times 100 MB);
  hazır önbellekle uygulama ~500 MB altında kalır. Önbellek açılamazsa (ör. farklı numpy
  sürümü) silinir ve planlayıcı onu GTFS'ten yeniden üretir.
* Yol ağı: tam İzmir ağı (data/izmir_full_drive.graphml) yoksa repodaki Buca ağı
  (data/izmir_drive_graph.graphml) kullanılır. Buca dışından başlayan araba
  rotaları bu durumda bulunamayabilir; arayüz bunu kullanıcıya gösterir.

Yerelde tüm veri indirildiyse hiçbir şey değişmez.
"""
from __future__ import annotations

import glob
import os
import pickle
import shutil
import zipfile

import core.planner as planner

ROOT = os.path.dirname(os.path.abspath(__file__))
ARCHIVE_DIR = os.path.join(ROOT, "deploy_data", "gtfs")
COMPACT_FULL_GRAPH = os.path.join(ROOT, "deploy_data", "izmir_full_drive.compact.json.gz")
BUCA_GRAPH = os.path.join(ROOT, "data", "izmir_drive_graph.graphml")
FEEDS = ("eshot", "izban", "metro", "tram")


def _extract_flat(zip_path: str, out_dir: str) -> None:
    """scripts/download_gtfs.py ile aynı: alt klasörleri düzleştirerek .txt dosyalarını çıkarır."""
    os.makedirs(out_dir, exist_ok=True)
    with zipfile.ZipFile(zip_path) as zf:
        for member in zf.infolist():
            name = os.path.basename(member.filename)
            if member.is_dir() or not name:
                continue
            with zf.open(member) as src, open(os.path.join(out_dir, name), "wb") as dst:
                dst.write(src.read())


def prepare() -> dict:
    """Eksik veriyi tamamlar. Döner: {"road_graph": "full"|"buca"|None, "missing": [komutlar]}."""
    missing: list[str] = []

    for feed in FEEDS:
        out = os.path.join(planner.GTFS_ROOT, feed)
        archive = os.path.join(ARCHIVE_DIR, f"{feed}.zip")
        if not os.path.exists(os.path.join(out, "stops.txt")) and os.path.exists(archive):
            _extract_flat(archive, out)
    for cached in glob.glob(os.path.join(ARCHIVE_DIR, "_patterns_v2_*.pkl")):
        target = os.path.join(planner.GTFS_ROOT, os.path.basename(cached))
        if os.path.isdir(planner.GTFS_ROOT) and not os.path.exists(target):
            shutil.copyfile(cached, target)
            try:
                with open(target, "rb") as f:
                    pickle.load(f)
            except Exception:
                os.remove(target)
    if not os.path.isdir(planner.GTFS_ROOT):
        missing.append("python scripts/download_gtfs.py")

    if os.path.exists(COMPACT_FULL_GRAPH):
        planner.ROAD_PATH = COMPACT_FULL_GRAPH
        road = "full"
    elif os.path.exists(planner.ROAD_PATH):
        road = "full" if planner.ROAD_PATH != BUCA_GRAPH else "buca"
    elif os.path.exists(BUCA_GRAPH):
        planner.ROAD_PATH = BUCA_GRAPH   # plan_route modül değişkenini çağrı anında okur
        road = "buca"
    else:
        road = None
        missing.append("python scripts/download_izmir_graph.py")

    return {"road_graph": road, "missing": missing}
