# Değerlendirme: Zirve Saatlerde Geç Kalma (Klasik Dijkstra, Beklenen Maliyetli Dijkstra ve MDP)

Proje planındaki başarı ölçütü: **zirve saatlerde, klasik en kısa yola göre geç kalmada yüzde iyileşme.**
Bu belge ölçümün nasıl yapıldığını, üç yöntemin karşılaştırmalı sonuçlarını ve modelin sınırlarını
anlatır. Ölçüm `scripts/benchmark_lateness.py` ile yapıldı; yolculuk bazında sonuçlar
`docs/degerlendirme/` altındaki CSV dosyalarındadır.

> **Temel bulgu:** Mevcut modelde **MDP** ile **beklenen maliyetli statik Dijkstra** pratikte aynı
> sonuçları üretmektedir (araba `16,9` vs `16,9 dk`, toplu taşıma `63,2` vs `63,2 dk`). Klasik
> (trafiksiz) Dijkstra'ya karşı elde edilen iyileşme, MDP'nin yolda uyarlanmasından değil, **trafik ve
> gecikme bilgisinin modele dahil edilmesinden** kaynaklanmaktadır. Bunun nedeni kenar sonuçlarının
> birbirinden bağımsız olması (bir segmentteki gecikmenin sonraki segmentler hakkında bilgi taşımaması)
> ve amaç fonksiyonunun riske duyarsız olmasıdır.

## 1. Yöntem

**Model.** Yol ağı, kampüs kapıları (`attach_campus_goal`), başlangıç/hedef durak bağlantısı
(`attach_point`, 900 m yarıçap içindeki tüm aktif duraklar), koridor alt grafı ve gecikme matrisi
`core/planner.py` ile birebir aynı şekilde kurulur. Belirsizlik,
`RoutingMDPAgent.get_transition_states_and_probs()` içindeki iki sonuçlu geçişlerdir:

- **Saatlik koridor trafik verisi (tarihsel — canlı trafik değildir):** TomTom Routing API
  (`scripts/build_tomtom_corridors.py`, `departAt` + `traffic=true` + `computeTravelTimeFor=all`) ile
  İzmir'in **20 ana ulaşım koridoru** (Görece–Akçay, Gaziemir–Çevreyolu, Yeşildere, Şirinyer–Doğuş,
  Altınyol, Ankara Cd., Balçova–Çevreyolu vb.) için hafta içi `06:00–23:00` ve hafta sonu seçili
  saatlerde gerçek tarihsel çarpanlar (`historicTrafficTravelTimeInSeconds / noTrafficTravelTimeInSeconds`)
  çekilerek `data/traffic_snapshots/` altına kaydedilmiştir (26 saatlik dosya, ~825 GPS noktası/saat).
  Koridor dışı ara sokaklarda 20 koridorun saatlik medyanı, olay/kaza riskinde (`p_heavy`) ise İZBB
  İZUM açık verisi kullanılır.
- **Araba (`DRIVE`):** trafik çarpanı `m(t)` için hafif (`0,85m`) / ağır (`1,4m`) sıkışıklık.
- **Toplu taşıma — biniş/aktarma:** sefer zamanında (`1 - r`) veya rötarlı (`r`), rötarda bekleme
  süresi `2,5` kat artar.
- **Toplu taşıma — ESHOT araç içi:** GTFS tarifesi ortalama trafiği kısmen içerdiğinden araç içi
  süre `(baz_m(t) / açık_hava_günlük_ort) · hava_katsayısı` ile ölçeklenir (gece alt sınırı `0,85`,
  üst sınır `2,5`).
- **Raylı sistem araç içi (İZBAN, Metro, Tramvay) ve yürüme:** deterministiktir.

**Karşılaştırılan üç yöntem.**

| Yöntem | Kapı seçimi | Rota |
|---|---|---|
| Klasik Dijkstra | Trafiksiz süreye göre en yakın açık kapı | Trafiksiz en kısa süreli yol, yola çıkmadan sabitlenir |
| Beklenen maliyetli Dijkstra | Kalkış saatindeki beklenen süreye göre en yakın açık kapı | Kalkış saatindeki beklenen kenar maliyetleriyle statik en kısa yol |
| MDP ajanı | Beklenen süresi en küçük açık kapı | Her adımda o anki gerçek saate göre Value Iteration politikası |

**Senaryolar ve kapsam.** Hafta içi, açık hava, kalkış `08:00` ve `17:30`; ESHOT durak konumlarından
14 başlangıç noktası × 2 saat = **28 yolculuk** × 300 ortak rastgele gün (common random numbers).
Bütçe = pay × klasik Dijkstra rotasının o saatteki beklenen süresi (`1,00`, `1,05`, `1,10`). Tüm
sonuçlar repodaki `deploy_data/` ve `data/traffic_snapshots/` verileriyle birebir yeniden üretilebilir.

### TomTom Referans Süre Doğrulaması (Araba, hafta içi, açık hava)

| Rota ve Saat | TomTom Routing API (Referans) | Bizim MDP Ajanı | Fark |
|---|---|---|---|
| Görece → 2. Kapı `08:30` | 20,5 dk | 22,0 dk | +1,5 dk |
| Görece → 2. Kapı `10:30` | 17,3 dk | 18,8 dk | +1,5 dk |
| Görece → 2. Kapı `18:00` | 20,3 dk | 21,2 dk | +0,9 dk |
| Konak → Hukuk `08:30` | 26,0 dk | 25,4 dk | -0,6 dk |
| Konak → Hukuk `10:30` | 24,6 dk | 23,8 dk | -0,8 dk |
| Konak → Hukuk `18:00` | 28,9 dk | 29,3 dk | +0,4 dk |

## 2. Sonuçlar

### Özet Karşılaştırma (%10 pay, korelasyon 0,6; 28 yolculuk × 300 gün)

| Mod / Metrik | Klasik Dijkstra | Beklenen maliyetli Dijkstra | MDP |
|---|---|---|---|
| Araba — ortalama süre | 17,3 dk | 16,9 dk | 16,9 dk |
| Araba — geç kalma (%10 pay) | %15,2 | %11,0 | %11,0 |
| Toplu taşıma — ortalama süre | 63,6 dk | 63,2 dk | 63,2 dk |
| Toplu taşıma — geç kalma (%10 pay) | %30,2 | %28,9 | %28,8 |

### 2.1 Toplu taşıma (korelasyon 0,6; 28 yolculuk × 300 gün)

| Bütçe | Geç MDP | Geç Exp-Dijk | Geç Klasik | İyileşme (MDP vs Klasik) | Gecikme MDP | Gecikme Exp-Dijk | Gecikme Klasik | İyileşme |
|---|---|---|---|---|---|---|---|---|
| Pay yok | %45,6 | %45,4 | %47,3 | %3,5 | 4,10 dk | 4,08 dk | 4,47 dk | %8,4 |
| %5 pay | %34,8 | %34,6 | %37,0 | %6,0 | 2,88 dk | 2,87 dk | 3,15 dk | %8,8 |
| **%10 pay** | **%28,8** | **%28,9** | **%30,2** | **%4,6** | **1,93 dk** | **1,92 dk** | **2,13 dk** | **%9,2** |

Ortalama süre: MDP `63,2 dk` | Exp-Dijkstra `63,2 dk` | Klasik Dijkstra `63,6 dk`.
P90: MDP `78,4 dk` | Exp-Dijkstra `78,3 dk` | Klasik Dijkstra `79,2 dk`.

TomTom koridor medyanları gerçekçi hız seviyelerinde olduğundan (`08:00 = 1,32`, `17:00 = 1,40`),
toplu taşıma süreleri şişmeden GTFS gerçekçiliğinde kalmaktadır (Şirinyer 08:00 `43,4 dk`, Bornova
08:00 `62,6 dk`). 28 yolculuğun çoğunda üç yöntem aynı rotayı seçerken, en belirgin fark Gaziemir
17:30'da (`101,9` vs `108,4 dk`, geç kalma `%14,3` vs `%29,7`) ve Kemer/Karşıyaka 08:00'de ortaya
çıkmaktadır.

### 2.2 Araba (korelasyon 0,6; tam İzmir, 28 yolculuk × 300 gün)

| Bütçe | Geç MDP | Geç Exp-Dijk | Geç Klasik | İyileşme (MDP vs Klasik) | Gecikme MDP | Gecikme Exp-Dijk | Gecikme Klasik | İyileşme |
|---|---|---|---|---|---|---|---|---|
| Pay yok | %32,8 | %32,8 | %40,4 | %18,7 | 0,46 dk | 0,46 dk | 0,63 dk | %26,6 |
| %5 pay | %19,3 | %19,3 | %25,0 | %22,6 | 0,24 dk | 0,24 dk | 0,35 dk | %30,4 |
| **%10 pay** | **%11,0** | **%11,0** | **%15,2** | **%27,8** | **0,11 dk** | **0,11 dk** | **0,17 dk** | **%34,3** |

Ortalama süre: MDP `16,9 dk` | Exp-Dijkstra `16,9 dk` | Klasik Dijkstra `17,3 dk`.
P90: MDP `19,1 dk` | Exp-Dijkstra `19,1 dk` | Klasik Dijkstra `19,7 dk`.

**Yorum.** Gerçek TomTom koridor hızları eklendiğinde önceki varsayımsal `motorway = 0,55` sapması
ortadan kalkmıştır: örneğin Kemer 08:00/17:30 artık 20 km'lik çevre yolu yerine doğrudan Hukuk
kapısını (`21,3 / 24,0 dk`) seçmektedir. Akşam zirvesinde (`17:30`) Üçyol (`26,9` vs `29,1 dk`, geç
kalma `%0,7` vs `%18,3`), Konak (`28,4` vs `30,2 dk`, `%4,3` vs `%16,7`) ve Göksu (`12,7` vs
`13,9 dk`, `%3,7` vs `%18,7`) için çevreyolu + Üst Giriş hâlâ gerçek avantaj sağlamaktadır.

### 2.3 Araba, bağımsız kenarlar (korelasyon 0; tam İzmir, 28 yolculuk)

| Bütçe | Geç MDP | Geç Exp-Dijk | Geç Klasik | İyileşme | Gecikme MDP | Gecikme Exp-Dijk | Gecikme Klasik | İyileşme |
|---|---|---|---|---|---|---|---|---|
| Pay yok | %29,3 | %29,3 | %46,3 | %36,8 | 0,12 dk | 0,12 dk | 0,20 dk | %40,7 |
| %5 pay | %3,5 | %3,5 | %5,8 | %39,7 | 0,01 dk | 0,01 dk | 0,03 dk | %45,6 |
| %10 pay | %0,5 | %0,5 | %0,7 | %33,9 | 0,00 dk | 0,00 dk | 0,00 dk | %34,6 |

Ortalama süre: MDP `16,9 dk` | Exp-Dijkstra `16,9 dk` | Klasik Dijkstra `17,2 dk` (P90 `17,6 / 17,6 / 17,9 dk`).

## 3. Sınırlar ve Gözlemler

1. **MDP ≈ Beklenen maliyetli Dijkstra.** Kenar geçişleri bağımsız olduğundan yolda gözlenen gecikme
   sonraki segmentlerin olasılıklarını güncellemez; ajan ayrıca riske duyarsızdır (yalnızca ortalama
   süreyi küçültür).
2. **Korelasyon değeri (0,6) varsayımdır.**
3. **TomTom verisi tarihsel koridor profilidir (canlı trafik değildir).** 20 ana koridorun 2027-01-13
   (Çarşamba) ve 2027-01-16 (Cumartesi) referans günleri için çekilen saatlik tarihsel profilleridir;
   `scripts/calibrate_izum.py` yeniden çalıştırılırsa profilin üzerine İZUM kalibrasyonu yazılır.
4. **GTFS sıklık modeli ve aktarma cezası.** GTFS saat tablosu olarak değil kalkış saatindeki sıklık
   (`bekleme = 30 / sefer_sayısı`) olarak kullanılır; İZBAN takvimi 01.01.2025'te sona ermiştir.
   Toplu taşıma maliyetine her inişte 5 dk aktarma cezası eklenir.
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

Repodaki `deploy_data/` ve `data/traffic_snapshots/` verileriyle (varsayılan `--seed 7`) tüm sonuçlar
birebir tekrarlanır.
