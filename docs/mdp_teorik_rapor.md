# Tınaztepe Akıllı Rotalama Ajanı: MDP Teorik Mimarisi

## 1. Problem Tanımı
İzmir'in bir noktasından DEÜ Tınaztepe Kampüsü'ne, belirsiz trafik ve sefer gecikmeleri altında **beklenen varış süresini minimize eden** bir politika bulmak. Klasik Dijkstra/A* kenar maliyetlerini trafiksiz ve sabit varsayar. Gerçekte süre zamana bağlı ve rastgeledir. Bu yüzden problem bir Markov Karar Süreci (MDP) olarak, yani **stokastik en kısa yol problemi** olarak modellenmiştir.

## 2. MDP Bileşenleri

| Bileşen | Tanım | Kod |
|---|---|---|
| Durum uzayı S | (düğüm/durak, günün saati [dk], ulaşım türü) | `TinaztepeMDPState` |
| Eylem kümesi A(s) | Komşu düğüme sürüş, hatta binme, aktarma, yürüme | `TinaztepeAction`, `get_actions` |
| Geçiş olasılığı T(s'\|s,a) | Trafik/rötara bağlı varış zamanı dağılımı | `get_transition_states_and_probs` |
| Maliyet Cost(s,a,s') | Geçişte harcanan süre (dk) | `cost_functions.py` |
| Terminal durum | Tınaztepe düğümü, V = 0 | `is_end` |
| İskonto γ | 1.0 (standart stokastik en kısa yol) | `discount` |

## 3. Maliyet Fonksiyonları
**Araba:**
`C_car = (L / v) · 60 · m + w_ışık`
L uzunluk (km), v hız sınırı (km/s), m ∈ [1.0, 2.5] gün/saat trafik katsayısı, w_ışık kavşak bekleme süresi (dk).

**Toplu taşıma:**
`C_transit = t_yürüme + t_bekleme · ρ + t_araç (+ P_aktarma)`
ρ ≥ 1 sefer gecikme riski çarpanı, P_aktarma aktarma cezası (varsayılan 5 dk).

## 4. Geçiş (Belirsizlik) Modeli
- **Sürüş (`DRIVE`):** Nominal trafik katsayısı `m` için hafif trafik `0.85·m` (alt sınır 1.0), ağır trafik `1.4·m` (üst sınır 2.5) olur. Ağır trafik olasılığı `p_heavy`, baz sıkışıklık ve İZUM olay/kaza riskinden `[0.05, 0.88]` aralığında hesaplanır.
- **ESHOT araç içi (`BOARD`, `in_vehicle_min > 0`):** GTFS tarifesi ortalama trafiği kısmen içerdiğinden araç içi süre `(baz_m(t) / açık_hava_günlük_ort) · hava_katsayısı` ile ölçeklenir; gece alt sınırı `0.85`, üst sınır `2.5`'tir.
- **Biniş/Aktarma (`BOARD` biniş, `TRANSFER`):** Rötar olasılığı `r` için sefer `1-r` olasılıkla zamanında gelir (`ρ = 1`), `r` olasılıkla rötarlıdır (`ρ = 2.5`).
- **Raylı araç içi (İZBAN, Metro, Tramvay) ve Yürüme (`WALK`):** Karayolu trafiğinden bağımsız ve deterministiktir.

Sonraki durumun saati `t' = t + maliyet` olarak güncellenir. Bu sayede model zamana bağımlı olur (Markov özelliği, saat durumun parçası olduğu için korunur).

## 5. Bellman Denklemi ve Value Iteration

```
Q(s,a) = Σ_{s'} T(s'|s,a) · [ Cost(s,a,s') + γ · V(s') ]
V(s)   = min_a Q(s,a)
π(s)   = argmin_a Q(s,a)
```

Value Iteration, 5 dakikalık zaman kovaları (`TIME_BUCKET_MIN = 5`) üzerinde zaman ufkundan geriye doğru öncelikli tarama (prioritized sweeping) ile çözülür.

## 6. Klasik Algoritmalarla Fark ve Sınırlar
- **Klasik (trafiksiz) Dijkstra:** Yalnızca serbest akış süresini (`free_min`) kullanır; trafik yoğunluğunu ve rötar olasılığını görmez.
- **Beklenen maliyetli Dijkstra:** Kalkış saatindeki beklenen kenar maliyetleriyle tek bir statik rota seçer.
- **MDP ajanı:** Duruma ve saate göre karar veren bir politika üretir; ancak mevcut amaç fonksiyonu **riske duyarsızdır (risk-neutral)** — yalnızca **beklenen varış süresini** minimize eder, geç kalma varyansını ayrıca cezalandırmaz. Ayrıca kenar geçişleri birbirinden bağımsız olduğundan, bir segmentteki gecikme sonraki segmentlerin olasılıklarını güncellemez; bu nedenle mevcut modelde MDP, beklenen maliyetli Dijkstra ile pratikte aynı sonuçları üretmektedir (bkz. `docs/degerlendirme.md`). Riske duyarlı hedef / geç kalma cezası ve gün düzeyi gizli trafik durumu gelecek çalışma kapsamındadır.

## 7. Veri Katmanı ve Ulaşım Altyapısı (K1)
- **Karayolu Ağı (OSMnx & GraphML):** OpenStreetMap üzerinden Buca prototip grafı ve tam kentsel İzmir sürüş ağı (`deploy_data/izmir_full_drive.compact.json.gz` — `61.668` bağlı düğüm) hazırlanmıştır. `core/graph_adapter.py` yol uzunluklarını (`length_km`), hız limitlerini (`speed_kph`), kavşak/ışık gecikmelerini (`signal_wait_min`) ve serbest akış sürelerini (`free_min`) çıkarır.
- **Çok Modlu Toplu Taşıma Ağı (GTFS):** **ESHOT, İZBAN, İzmir Metro ve Tramvay** olmak üzere 4 resmi GTFS kaynağı (`scripts/download_gtfs.py`) tek graf altında birleştirilmiştir (`core/transit_graph.py`). Başlangıç/hedef noktası 900 m yarıçap içindeki tüm aktif duraklara bağlanır (`attach_point`); moda özgü baz rötar riskleri (Metro %3, Tramvay %7, İZBAN %12, ESHOT %22) ve 350 m aktarma yürüyüşleri grafa eklenmiştir.
- **Kampüs Giriş Kapısı Kısıtları:** Buca Metrosu inşaatı nedeniyle kapalı olan **Batı Kapısı** devre dışı bırakılmış; rota planlayıcı yalnızca aktif **Hukuk Fakültesi Kapısı** ve **Üst Giriş / Doğu Kapısı** üzerinden çalışmaktadır (`core/campus.py`).
- **Trafik Profili ve Doğrulama:** Hafta içi `06:00–20:00` saatlik trafik çarpanları TomTom Traffic Index İzmir 2025 şehir ortalaması araba sürelerinden (~15,5 dk serbest akışa bölünerek); diğer saatler, hafta sonu ve olay/kaza riski (`p_heavy`) İZBB İZUM'un **72.967 kayıtlık birleşik veri tabanından** (19.003 hız/süre + 28.484 araç sayımı + 25.480 kaza/arıza) alınmıştır. Bu varsayılan katman **tarihsel profildir, canlı trafik değildir**. **21/21 birim test (`tests/test_core.py`)** ile doğrulanmıştır.

## 8. Mevcut Varsayımlar ve Sınırlar
- Zaman 5 dakikalık dilimlere ayrıklaştırılmıştır.
- Yol ağı kentsel İzmir sınırlarını (Urla–Menderes–Çiğli–Karşıyaka–Bornova–Buca–Gaziemir) kapsar.
- İZBAN GTFS takvim verisi 01.01.2025 tarihinde sona erdiğinden sefer düzeni ve hat sıklığı referansı olarak kullanılmaktadır; GTFS saat tablosu yerine saatlik sıklık (`bekleme = 30 / sefer_sayısı`) modeli uygulanır.
- Toplu taşıma süresine her inişte 5 dk aktarma cezası (`transfer_penalty_min`) eklenir; bu bileşen fiziksel yolculuk süresine değil algılanan zahmet maliyetine karşılık gelir.
- `.env` dosyasında `HERE_API_KEY` veya `TOMTOM_API_KEY` tanımlanmadıkça canlı trafik verisi kullanılmaz.
