# Değerlendirme: Zirve Saatlerde Geç Kalma (Klasik Dijkstra, Beklenen Maliyetli Dijkstra ve MDP)

Proje planındaki başarı ölçütü: **zirve saatlerde, klasik en kısa yola göre geç kalmada yüzde iyileşme.**
Bu belge ölçümün nasıl yapıldığını, üç yöntemin karşılaştırmalı sonuçlarını ve modelin sınırlarını
anlatır. Ölçüm `scripts/benchmark_lateness.py` ile yapıldı; yolculuk bazında sonuçlar
`docs/degerlendirme/` altındaki CSV dosyalarındadır.

> **Temel bulgu:** Mevcut modelde **MDP** ile **beklenen maliyetli statik Dijkstra** pratikte aynı
> sonuçları üretmektedir (araba `21,9` vs `21,9 dk`, toplu taşıma `72,7` vs `72,6 dk`). Klasik
> (trafiksiz) Dijkstra'ya karşı elde edilen iyileşme, MDP'nin yolda uyarlanmasından değil, **trafik ve
> gecikme bilgisinin modele dahil edilmesinden** kaynaklanmaktadır. Bunun nedeni kenar sonuçlarının
> birbirinden bağımsız olması (bir segmentteki gecikmenin sonraki segmentler hakkında bilgi taşımaması)
> ve amaç fonksiyonunun riske duyarsız olmasıdır.

## 1. Yöntem

**Model.** Yol ağı, kampüs kapıları (`attach_campus_goal`), başlangıç/hedef durak bağlantısı
(`attach_point`, 900 m yarıçap içindeki tüm aktif duraklar), koridor alt grafı ve gecikme matrisi
`core/planner.py` ile birebir aynı şekilde kurulur. Belirsizlik,
`RoutingMDPAgent.get_transition_states_and_probs()` içindeki iki sonuçlu geçişlerdir:

- **Saatlik trafik profili (tarihsel — canlı trafik değildir):** Hafta içi `06:00–20:00` saatlik
  baz çarpanları TomTom Traffic Index İzmir 2025 şehir ortalaması araba sürelerinden (~15,5 dk
  serbest akışa bölünerek elde edilen yaklaşık değerler) alınmıştır; diğer saatler, hafta sonu ve
  olay/kaza riski (`p_heavy`) İZBB İZUM açık verisinden gelir.
- **Araba (`DRIVE`):** trafik çarpanı `m(t)` için hafif (`0,85m`) / ağır (`1,4m`) sıkışıklık.
- **Toplu taşıma — biniş/aktarma:** sefer zamanında (`1 - r`) veya rötarlı (`r`), rötarda bekleme
  süresi `2,5` kat artar.
- **Toplu taşıma — ESHOT araç içi:** GTFS tarifesi ortalama trafiği kısmen içerdiğinden araç içi
  süre `(baz_m(t) / açık_hava_günlük_ort) · hava_katsayısı` ile ölçeklenir (gece alt sınırı `0,85`,
  üst sınır `2,5`; hava etkisi günlük ortalamadan ayrı uygulanır).
- **Raylı sistem araç içi (İZBAN, Metro, Tramvay) ve yürüme:** deterministiktir.

**Karşılaştırılan üç yöntem.**

| Yöntem | Kapı seçimi | Rota |
|---|---|---|
| Klasik Dijkstra | Trafiksiz süreye göre en yakın açık kapı | Trafiksiz en kısa süreli yol, yola çıkmadan sabitlenir |
| Beklenen maliyetli Dijkstra | Kalkış saatindeki beklenen süreye göre en yakın açık kapı | Kalkış saatindeki beklenen kenar maliyetleriyle statik en kısa yol |
| MDP ajanı | Beklenen süresi en küçük açık kapı | Her adımda o anki gerçek saate göre Value Iteration politikası |

**Senaryolar.** Her yolculuk 300 rastgele "gün" üzerinde simüle edilir. Üç yöntem aynı günleri görür
(common random numbers): aynı yol parçası, aynı gün ve aynı saat diliminde üç yöntem için de aynı
şekilde hafif ya da ağır olur.

**Geç kalma tanımı.** Öğrencinin yola ayırdığı süre (bütçe) aşılırsa geç kalınmış sayılır.
Bütçe = pay × klasik Dijkstra rotasının o saatteki beklenen süresi (pay: `1,00`, `1,05`, `1,10`).

**Kapsam.** Hafta içi, açık hava, kalkış `08:00` ve `17:30`; ESHOT durak konumlarından 14 başlangıç
noktası × 2 saat = **28 yolculuk** (hem toplu taşıma hem tam İzmir araba ağı). Tüm sonuçlar repodaki
`deploy_data/` verisiyle birebir yeniden üretilebilir.

### Gün içi trafik korelasyonu (eklenen varsayım)

Ekibin modelinde her yol parçasının hafif/ağır olması **birbirinden bağımsızdır**. Kötü bir trafik
gününde yolların birlikte yavaşlamasını yansıtmak için benchmark'ta Gauss kopulası (`--corr`) bulunur:

- `--corr 0`: ekibin modeli olduğu gibi (bağımsız kenarlar)
- `--corr 0.6`: ana sonuçlarda kullanılan değer. **Bu değer ölçülmüş bir veri değil, varsayımdır.**

## 2. Sonuçlar

### Özet Karşılaştırma (%10 pay, korelasyon 0,6; 28 yolculuk × 300 gün)

| Mod / Metrik | Klasik Dijkstra | Beklenen maliyetli Dijkstra | MDP |
|---|---|---|---|
| Araba — ortalama süre | 22,8 dk | 21,9 dk | 21,9 dk |
| Araba — geç kalma (%10 pay) | %14,3 | %9,2 | %9,2 |
| Toplu taşıma — ortalama süre | 74,7 dk | 72,6 dk | 72,7 dk |
| Toplu taşıma — geç kalma (%10 pay) | %31,2 | %26,9 | %26,9 |

### 2.1 Toplu taşıma (korelasyon 0,6; 28 yolculuk × 300 gün)

| Bütçe | Geç MDP | Geç Exp-Dijk | Geç Klasik | İyileşme (MDP vs Klasik) | Gecikme MDP | Gecikme Exp-Dijk | Gecikme Klasik | İyileşme |
|---|---|---|---|---|---|---|---|---|
| Pay yok | %43,1 | %42,5 | %47,6 | %9,6 | 4,11 dk | 4,10 dk | 5,11 dk | %19,6 |
| %5 pay | %33,7 | %34,1 | %39,3 | %14,3 | 2,76 dk | 2,75 dk | 3,48 dk | %20,6 |
| **%10 pay** | **%26,9** | **%26,9** | **%31,2** | **%13,8** | **1,74 dk** | **1,73 dk** | **2,19 dk** | **%20,8** |

Ortalama süre: MDP `72,7 dk` | Exp-Dijkstra `72,6 dk` | Klasik Dijkstra `74,7 dk`.
P90: MDP `88,2 dk` | Exp-Dijkstra `88,2 dk` | Klasik Dijkstra `91,1 dk`.

28 yolculuğun 17'sinde MDP ve klasik Dijkstra aynı sonucu veriyor; ortalama 2,0 dk'lık farkın büyük
bölümü uzun koridorlardan geliyor (Karşıyaka 17:30: `122,9` vs `143,5 dk`, geç kalma `%0,0` vs
`%25,0`; Gaziemir 17:30: `113,5` vs `131,6 dk`, geç kalma `%0,0` vs `%26,0`; Karşıyaka 08:00: `105,0`
vs `109,1 dk`). MDP ile Exp-Dijkstra hemen hemen her yolculukta aynı rotayı seçiyor.

### 2.2 Araba (korelasyon 0,6; tam İzmir, 28 yolculuk × 300 gün)

| Bütçe | Geç MDP | Geç Exp-Dijk | Geç Klasik | İyileşme (MDP vs Klasik) | Gecikme MDP | Gecikme Exp-Dijk | Gecikme Klasik | İyileşme |
|---|---|---|---|---|---|---|---|---|
| Pay yok | %34,9 | %34,9 | %47,6 | %26,7 | 0,50 dk | 0,50 dk | 0,85 dk | %41,4 |
| %5 pay | %19,2 | %19,2 | %28,9 | %33,8 | 0,23 dk | 0,23 dk | 0,42 dk | %44,8 |
| **%10 pay** | **%9,2** | **%9,2** | **%14,3** | **%35,6** | **0,09 dk** | **0,09 dk** | **0,18 dk** | **%47,5** |

Ortalama süre: MDP `21,9 dk` | Exp-Dijkstra `21,9 dk` | Klasik Dijkstra `22,8 dk`.
P90: MDP `24,7 dk` | Exp-Dijkstra `24,7 dk` | Klasik Dijkstra `25,7 dk`.

**Yorum.** MDP ve Exp-Dijkstra 28 yolculuğun tamamında birebir aynı ortalamayı ve geç kalma oranını
vermektedir. Klasik Dijkstra'ya karşı görülen 0,9 dk ortalama kazanç (Üçyol 17:30'da 4,0 dk, Konak
17:30'da 3,3 dk, Kemer 17:30'da 3,2 dk), İzmir Çevreyolu (`motorway`) + Üst Giriş tercihinden gelir
ve otoyol trafik duyarlılığı varsayımına (`ROAD_CLASS_SCALE["motorway"] = 0,55`) duyarlıdır.

### 2.3 Araba, bağımsız kenarlar (korelasyon 0; tam İzmir, 28 yolculuk)

| Bütçe | Geç MDP | Geç Exp-Dijk | Geç Klasik | İyileşme | Gecikme MDP | Gecikme Exp-Dijk | Gecikme Klasik | İyileşme |
|---|---|---|---|---|---|---|---|---|
| Pay yok | %24,7 | %24,7 | %48,4 | %48,9 | 0,13 dk | 0,13 dk | 0,27 dk | %51,3 |
| %5 pay | %4,2 | %4,2 | %6,7 | %37,6 | 0,02 dk | 0,02 dk | 0,04 dk | %39,9 |
| %10 pay | %0,8 | %0,8 | %1,1 | %26,7 | 0,00 dk | 0,00 dk | 0,00 dk | %39,4 |

Ortalama süre: MDP `21,8 dk` | Exp-Dijkstra `21,8 dk` | Klasik Dijkstra `22,7 dk` (P90 `22,9 / 22,9 / 23,6 dk`).

## 3. Sınırlar ve Gözlemler

1. **MDP ≈ Beklenen maliyetli Dijkstra.** Kenar geçişleri bağımsız olduğundan yolda gözlenen gecikme
   sonraki segmentlerin olasılıklarını güncellemez; ajan ayrıca riske duyarsızdır (yalnızca ortalama
   süreyi küçültür).
2. **Korelasyon değeri (0,6) ve yol sınıfı katsayıları (otoyol 0,55) varsayımdır.** Gerçek yolculuk
   kayıtlarıyla saha doğrulaması yapılmamıştır.
3. **Saatlik profil şehir ortalamasıdır (canlı trafik değildir).** TomTom 2025 İzmir hafta içi saatlik
   değerleri tüm şehir ortalaması araba sürelerinden türetilmiştir; `scripts/calibrate_izum.py` yeniden
   çalıştırılırsa üzerine İZUM kalibrasyonu yazılır (eski değerler `hourly_traffic_izum_backup` altında
   saklanmıştır).
4. **GTFS sıklık modeli ve aktarma cezası.** GTFS saat tablosu olarak değil kalkış saatindeki sıklık
   (`bekleme = 30 / sefer_sayısı`) olarak kullanılır; İZBAN takvimi 01.01.2025'te sona ermiştir.
   Toplu taşıma maliyetine her inişte 5 dk aktarma cezası eklenir (fiziksel süre değil zahmet cezası).
5. **ESHOT 390 GTFS tarifesi.** Resmi GTFS `stop_times.txt` dosyasında Ege Üniversitesi Hastanesi →
   Kampüs Çıkış tek segmenti 31–34 dk (toplam hat 38–41 dk) kayıtlıdır; veriye elle müdahale edilmedi.
6. **Monte Carlo hatası.** 300 gün ile tek bir yolculuğun geç kalma oranının standart hatası en fazla
   ~3 puandır.

## 4. Gelecek Çalışma

- **Gün düzeyi gizli trafik durumu (belief/state):** Ajan ilk segmentlerde "bugün kötü trafik günü"
  gözlemini yapıp kalan yolda rotasını uyarladığında MDP, statik Exp-Dijkstra'nın gerçekten önüne geçer.
- **Geç kalma cezası / riske duyarlı amaç:** Varış saati bütçesi aşıldığında ek ceza tanımlanarak
  doğrudan geç kalma oranı optimize edilebilir.
- **Saat tablosu tabanlı (timetable) toplu taşıma:** Sıklık yerine gerçek kalkış saatleri ve durak
  bağlantıları kullanılabilir.

## 5. Yeniden üretme

```bash
python scripts/benchmark_lateness.py --samples 300 --corr 0.6 --csv docs/degerlendirme/araba_korelasyon06.csv
python scripts/benchmark_lateness.py --samples 300 --corr 0   --csv docs/degerlendirme/araba_korelasyon0.csv
python scripts/benchmark_lateness.py --mode transit --samples 300 --corr 0.6 --csv docs/degerlendirme/toplu_tasima_korelasyon06.csv
```

Repodaki `deploy_data/` verisi ve varsayılan tohum (`--seed 7`) ile tüm sonuçlar birebir tekrarlanır.
