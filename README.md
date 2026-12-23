# Tınaztepe Akıllı Rotalama Ajanı

DEÜ Yapay Zeka dersi dönem projesi. İzmir'in herhangi bir noktasından DEÜ Tınaztepe Kampüsü'ne,
trafik ve sefer gecikmesi belirsizliği altında **beklenen varış süresini minimize eden**
MDP (Markov Karar Süreci) tabanlı rotalama ajanı. Araba ve çok modlu toplu taşıma
(ESHOT + İZBAN + İzmir Metro + Tramvay) desteklenir.

## Klasör yapısı

```
core/
  cost_functions.py   # Araba / toplu taşıma maliyet fonksiyonları        (K2)
  mdp_agent.py        # MDP durum-eylem-geçiş modeli, Value Iteration     (K2)
  delay_model.py      # Gün/saat bazlı trafik ve rötar tablosu            (K2, K1 verisiyle değişecek)
  graph_adapter.py    # OSMnx yol grafını ajan sözleşmesine çevirme       (K2)
  transit_graph.py    # ESHOT/İZBAN/Metro/Tramvay GTFS'ten toplu taşıma grafı (K2)
  planner.py          # Arayüz için tek giriş noktası: plan_route()       (K2)
  data_loader.py      # Buca grafı ve durak okuma                         (K1)
scripts/
  download_izmir_graph.py  # Tüm İzmir sürüş yol ağını indirir (~76 MB)
  download_gtfs.py         # ESHOT, İZBAN, Metro ve Tramvay GTFS verilerini indirir
  calibrate_izum.py        # İzmir Büyükşehir Belediyesi (İZUM) hız/sayım/kaza verilerinden MDP profilini kalibre eder
  capture_live_traffic.py  # HERE v7 / TomTom ile tüm İzmir sokaklarının canlı trafiğini çeker
data/
  izum_calibrated_profile.json  # 72.967 kayıtlık birleşik İZBB İZUM profili (19.003 hız/süre + 28.484 sayım + 25.480 kaza)
deploy_data/
  izmir_full_drive.compact.json.gz  # Sıkıştırılmış tam İzmir yol ağı (4,71 MB, 61.668 bağlı düğüm)
tests/test_core.py    # Birim testleri
docs/mdp_teorik_rapor.md
```

## Kurulum (Kişi 3 / Yeni Bilgisayar)

Büyük veri dosyaları (`izmir_full_drive.graphml` ~76 MB, `stop_times.txt` ~86 MB) GitHub'a
konulmaz (`.gitignore` içindedir); aşağıdaki komutlarla birkaç dakikada otomatik indirilir:

```bash
pip install -r requirements.txt
python scripts/download_izmir_graph.py   # Tüm İzmir yol ağı
python scripts/download_gtfs.py          # ESHOT + İZBAN + Metro + Tramvay GTFS
```

*(Not: `data/izum_calibrated_profile.json` ve `deploy_data/izmir_full_drive.compact.json.gz` repoda hazır gelir; İZBB İZUM Excel kaynaklarından sıfırdan üretmek isterseniz `python scripts/calibrate_izum.py` çalıştırabilirsiniz.)*

### İsteğe Bağlı: Sokak Bazlı Canlı Trafik (HERE Traffic v7 / TomTom)

Ücretsiz bir [HERE Developer](https://developer.here.com/) (aylık 250.000 ücretsiz istek) veya
[TomTom Developer](https://developer.tomtom.com/) anahtarı alıp proje kökünde `.env` dosyasına eklerseniz
sistem tüm İzmir sokaklarının anlık hız ve `jamFactor` verisini otomatik kullanır ve saatlik snapshot kaydeder:

```env
HERE_API_KEY=sizin_anahtariniz
```

```bash
python scripts/capture_live_traffic.py   # Anlık İzmir sokak trafiğini indirip saatlik snapshot kaydeder
```

## Arayüz Entegrasyonu (Kişi 3 İçin)

```python
from core.planner import plan_route

r = plan_route(
    lat=38.4189, lon=27.1287,
    hour=8,                # 0-23
    day_type="weekday",    # "weekday" | "saturday" | "sunday"
    mode="transit",        # "car" | "transit"
    weather="clear",       # "clear" | "rain" | "storm"
    gate="auto",           # "auto" (en hızlı açık kapı) | "hukuk" | "ust"
)
# r.entry_gate            -> Seçilen aktif kampüs girişi (okunabilir ad)
# r.gate_key              -> "hukuk" | "ust"
# r.expected_min          -> MDP beklenen varış süresi (dk)
# r.baseline_expected_min -> Klasik Dijkstra rotasının o saatteki süresi (dk)
# r.improvement_pct       -> İyileşme oranı (%)
# r.coords                -> Haritada çizilecek MDP rotası [(lat, lon), ...]
# r.baseline_coords       -> Karşılaştırma için Dijkstra rotası [(lat, lon), ...]
# r.lines                 -> Binilen hatlar (örn. ["İZBAN ...", "ESHOT 304"])
# r.steps                 -> Adım adım Türkçe yol tarifi listesi
# r.to_dict()             -> JSON'a hazır sözlük çıktısı
```

```bash
streamlit run app.py                            # harita arayüzü (K3)
python -m core.planner                          # örnek karşılaştırma
python core/mdp_agent.py                        # mock graf demosu
python -m unittest discover -s tests -v         # testler
python scripts/benchmark_lateness.py            # başarı ölçütü: zirve saatte geç kalma, MDP vs Dijkstra
```

**Canlı ortam (Streamlit Community Cloud):** ana dosya `app.py`, Python 3.12. `deploy_data.py` açılışta
`deploy_data/izmir_full_drive.compact.json.gz` (4,71 MB tam İzmir yol ağı) ve `deploy_data/gtfs/`
arşivlerini otomatik olarak hazırlar (~513 MB RAM).

## Yöntem (özet)

- **Durum:** (düğüm/durak, günün saati, ulaşım türü). **Eylem:** sür, yürü, bin, aktarma yap.
- **Geçiş:** arabada hafif/ağır trafik; toplu taşımada biniş/aktarma için zamanında/rötarlı sefer,
  ESHOT araç içi için ölçekli trafik dalları (raylı araç içi ve yürüme deterministiktir).
- **Maliyet:** araba `(L/v)·60·m + ışık`; toplu taşıma `yürüme + bekleme·ρ + araç içi + aktarma cezası`.
- **Çözüm:** Bellman denklemi, Value Iteration (hedef koridoru alt grafı ve 5 dk zaman kovaları üzerinde
  geriye doğru öncelikli tarama).
- **Taban çizgisi:** trafiksiz klasik Dijkstra ve kalkış saatindeki beklenen maliyetli statik Dijkstra.

## Varsayımlar ve sınırlar

- **Tarihsel Koridor Trafiği (canlı trafik değildir):** `scripts/build_tomtom_corridors.py` ile TomTom
  Routing API (`departAt` + `traffic=true`) üzerinden İzmir'in 20 ana koridoru için çekilen saatlik
  tarihsel trafik snapshot'ları (`data/traffic_snapshots/`, hafta içi 06–23 ve hafta sonu 08–22) ile
  İzmir Büyükşehir Belediyesi (İZUM) açık veri portalındaki **72.967 kayıtlık birleşik veri tabanından**
  (19.003 ana arter hız/süre ölçümü, 28.484 araç sayımı, 25.480 kaza/arıza kaydı) türetilen olay/kaza
  riski (`p_heavy`) kullanılır. `.env` içinde `HERE_API_KEY` / `TOMTOM_API_KEY` varsa 30 dk içindeki
  veriler "Canlı Trafik" etiketiyle öne alınır.
- Yol ağı: kentsel İzmir (Urla-Menderes-Çiğli-Karşıyaka-Bornova-Buca-Gaziemir). Dışı kapsam dışı.
- İZBAN takvim verisi eski (2022-2025); sefer düzeni olarak kullanılıyor.
- Zaman 5 dk çözünürlükte ayrıklaştırılmıştır.
