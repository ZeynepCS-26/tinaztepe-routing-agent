# Değerlendirme: Zirve Saatlerde Geç Kalma (MDP ve Klasik Dijkstra)

Proje planındaki başarı ölçütü: **zirve saatlerde, klasik en kısa yola göre geç kalmada yüzde iyileşme.**
Bu belge ölçümün nasıl yapıldığını, sonuçları ve sınırlarını anlatır. Ölçüm
`scripts/benchmark_lateness.py` ile yapıldı; yolculuk bazında sonuçlar `docs/degerlendirme/` altındaki
CSV dosyalarındadır.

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
- **Toplu taşıma — biniş/aktarma ve raylı araç içi:** sefer zamanında (`1 - r`) veya rötarlı (`r`),
  rötarda bekleme süresi `2,5` kat artar.
- **Toplu taşıma — ESHOT araç içi:** GTFS tarifesi ortalama trafiği kısmen içerdiğinden araç içi
  süre günlük ortalamaya göre ölçekli çarpanla (`m_rel = m(t) / günlük_ortalama_m`) hafif/ağır
  trafik dallarına ayrılır (`MIN_TRAFFIC_MULT` kırpması uygulanmaz); raylı sistemler (İZBAN, Metro,
  Tramvay) karayolu trafiğinden etkilenmez.

**Karşılaştırılan yöntemler.**

| Yöntem | Kapı seçimi | Rota |
|---|---|---|
| Klasik Dijkstra | Trafiksiz süreye göre en yakın açık kapı | Trafiksiz en kısa süreli yol, yola çıkmadan sabitlenir |
| MDP ajanı | Beklenen süresi en küçük açık kapı | Her adımda o anki gerçek saate göre Value Iteration politikası |

**Senaryolar.** Her yolculuk 300 rastgele "gün" üzerinde simüle edilir. İki yöntem aynı günleri görür
(common random numbers): aynı yol parçası, aynı gün ve aynı saat diliminde iki yöntem için de aynı
şekilde hafif ya da ağır olur. Bu sayede fark şanstan değil, rota seçiminden gelir. İki yöntemin aynı
rotayı seçtiği yolculuklarda sonuçlar birebir aynı çıkmaktadır; bu, düzeneğin doğruluk kontrolüdür.

**Geç kalma tanımı.** Öğrencinin yola ayırdığı süre (bütçe) aşılırsa geç kalınmış sayılır.
Bütçe = pay × Dijkstra rotasının o saatteki beklenen süresi. Pay olarak 1,00 (pay yok), 1,05 ve 1,10
kullanıldı. Raporlanan değerler:

- **Geç kalma oranı:** bütçenin aşıldığı günlerin yüzdesi
- **Ortalama gecikme:** bütçeyi aşan dakikaların tüm günler üzerinden ortalaması
- **P90:** kötü günlerdeki süre (günlerin %90'ı bu sürenin altında kalır)
- **İyileşme:** (Dijkstra − MDP) / Dijkstra

**Kapsam.** Hafta içi, açık hava, kalkış 08:00 ve 17:30. Başlangıç noktaları ESHOT durak
konumlarından alınan 14 noktadır (Şirinyer Aktarma, Buca Belediye, Buca Kooperatif, Adatepe, Evka-1,
Kozağaç, Göksu, Kemer Aktarma, Üçyol Metro, Konak, Halkapınar, Bornova, Karşıyaka, Gaziemir). Tam
İzmir yol ağı (`deploy_data/izmir_full_drive.compact.json.gz`) kullanıldığı için hem toplu taşımada
hem arabada 14 noktanın tamamı (28 yolculuk) ölçülmüştür.

### Gün içi trafik korelasyonu (eklenen varsayım)

Ekibin modelinde her yol parçasının hafif/ağır olması **birbirinden bağımsızdır**. Bir araba yolculuğu
yüzlerce yol parçasından oluştuğu için iyi ve kötü şanslar birbirini götürür ve toplam süre neredeyse
hiç değişmez (araba için P90 ortalamanın yalnızca ~%5 üstünde). Bu modelde %10 payla neredeyse kimse
geç kalmaz.

Gerçekte ise kötü bir trafik gününde yolların çoğu birlikte yavaşlar. Bunu yansıtmak için
benchmark'a `--corr` seçeneği eklendi (Gauss kopulası). Her yol parçasının hafif/ağır olasılığı ekibin
modelindeki gibi kalır; yalnızca aynı gündeki parçalar birlikte iyi ya da kötü olur.

- `--corr 0`: ekibin modeli olduğu gibi (bağımsız yol parçaları)
- `--corr 0.6`: ana sonuçlarda kullanılan değer. **Bu değer ölçülmüş bir veri değil, varsayımdır.**

## 2. Sonuçlar

### 2.1 Toplu taşıma (korelasyon 0,6; 28 yolculuk × 300 gün)

| Bütçe | Geç kalma MDP | Geç kalma Dijkstra | İyileşme | Ort. gecikme MDP | Ort. gecikme Dijkstra | İyileşme |
|---|---|---|---|---|---|---|
| Pay yok | %45,2 | %47,7 | %5,2 | 4,07 dk | 4,61 dk | %11,8 |
| %5 pay | %34,8 | %37,4 | %7,0 | 2,69 dk | 3,08 dk | %12,8 |
| **%10 pay** | **%26,4** | **%28,9** | **%8,7** | **1,68 dk** | **1,92 dk** | **%12,6** |

Ortalama süre MDP 71,6 dk, Dijkstra 72,5 dk. P90: MDP 86,2 dk, Dijkstra 87,8 dk.

| Saat | Geç kalma (%10 pay) MDP / Dijkstra | Ort. gecikme MDP / Dijkstra |
|---|---|---|
| 08:00 | %26,7 / %28,3 | 1,80 / 2,08 dk |
| 17:30 | %26,0 / %29,5 | 1,56 / 1,76 dk |

28 yolculuğun 17'sinde iki yöntem aynı rotayı seçiyor; fark kalan 11 yolculuktan geliyor:

| Yolculuk | Ortalama MDP / Dijkstra | P90 MDP / Dijkstra | Kapı (MDP / Dijk) | Geç kalma (%10 pay) MDP / Dijkstra |
|---|---|---|---|---|
| Şirinyer Aktarma 08:00 | 51,3 / 52,1 dk | 63,3 / 66,8 dk | hukuk / hukuk | %25,0 / %29,0 |
| Evka-1 08:00 | 72,5 / 73,4 dk | 88,0 / 90,2 dk | hukuk / hukuk | %24,3 / %30,3 |
| Konak 08:00 | 72,7 / 72,3 dk | 86,8 / 86,4 dk | hukuk / hukuk | %24,7 / %23,0 |
| Karşıyaka 08:00 | 102,2 / 105,7 dk | 119,0 / 133,1 dk | hukuk / ust | %11,0 / %24,7 |
| Gaziemir 08:00 | 95,4 / 95,3 dk | 112,5 / 114,5 dk | hukuk / hukuk | %19,0 / %19,7 |
| Evka-1 17:30 | 80,4 / 84,6 dk | 98,0 / 101,0 dk | hukuk / hukuk | %19,7 / %34,0 |
| Kemer Aktarma 17:30 | 98,9 / 104,4 dk | 117,6 / 121,2 dk | hukuk / hukuk | %13,7 / %25,3 |
| Üçyol Metro 17:30 | 104,6 / 101,7 dk | 118,0 / 118,8 dk | hukuk / hukuk | %27,7 / %26,3 |
| Konak 17:30 | 96,6 / 96,2 dk | 110,8 / 110,5 dk | hukuk / hukuk | %20,7 / %20,3 |
| Karşıyaka 17:30 | 121,0 / 138,7 dk | 140,4 / 158,2 dk | hukuk / ust | %0,0 / %25,3 |
| Gaziemir 17:30 | 111,8 / 110,1 dk | 125,5 / 124,3 dk | hukuk / hukuk | %17,7 / %16,0 |

**Yorum ve ödünleşim.** `attach_point` yarıçap sınırı (`k=10`) kaldırıldıktan sonra klasik Dijkstra da
900 m içindeki daha iyi duraklara erişebildiği için (ör. Bornova Metro, Göksu 171 durağı) iki yöntem
arasındaki yapay farklar ortadan kalkmıştır. Karşıyaka 17:30'da MDP 17,7 dk kazanç sağlarken (%0,0'a
karşı %25,3 geç kalma), Üçyol Metro 17:30 (+2,9 dk), Gaziemir 17:30 (+1,7 dk) ve Konak 08:00/17:30
(+0,4 dk) yolculuklarında MDP hafifçe geride kalmaktadır. Bunun başlıca nedeni, 17:30 → 18:00/19:00
saat geçişlerinde 5 dakikalık zaman kovası ayrıklaştırmasının kısa durak kenarlarında saati gecikmeli
ilerletmesidir.

### 2.2 Araba (korelasyon 0,6; tam İzmir, 28 yolculuk × 300 gün)

| Bütçe | Geç kalma MDP | Geç kalma Dijkstra | İyileşme | Ort. gecikme MDP | Ort. gecikme Dijkstra | İyileşme |
|---|---|---|---|---|---|---|
| Pay yok | %34,9 | %47,6 | %26,7 | 0,50 dk | 0,85 dk | %41,4 |
| %5 pay | %19,2 | %28,9 | %33,8 | 0,23 dk | 0,42 dk | %44,8 |
| **%10 pay** | **%9,2** | **%14,3** | **%35,6** | **0,09 dk** | **0,18 dk** | **%47,5** |

Ortalama süre MDP 21,9 dk, Dijkstra 22,8 dk. P90: MDP 24,7 dk, Dijkstra 25,7 dk.

**Yorum.** Tam İzmir yol ağıyla Kemer, Üçyol, Konak ve Göksu gibi noktalarda MDP'nin İzmir Çevreyolu +
Üst Giriş'i seçmesi (Dijkstra'nın trafiksiz sürede Hukuk kapısına gitmesine karşı) 2–4 dakikalık gerçek
farklar yaratıyor (ör. Üçyol 17:30: 35,3'e karşı 39,3 dk; Kemer 17:30: 31,8'e karşı 35,0 dk; Konak
17:30: 39,3'e karşı 42,6 dk). Buna karşın 28 yolculuğun genel ortalamasında fark 0,9 dk düzeyindedir ve
6 yolculukta iki yöntem aynı rotayı seçer. Bütçe dar olduğu için küçük ortalama farkları yüksek yüzde
iyileşmeler üretmektedir.

### 2.3 Araba, ekibin modeli olduğu gibi (korelasyon 0; tam İzmir, 28 yolculuk)

| Bütçe | Geç kalma MDP | Geç kalma Dijkstra | İyileşme | Ort. gecikme MDP | Ort. gecikme Dijkstra | İyileşme |
|---|---|---|---|---|---|---|
| Pay yok | %24,7 | %48,4 | %48,9 | 0,13 dk | 0,27 dk | %51,3 |
| %5 pay | %4,2 | %6,7 | %37,6 | 0,02 dk | 0,04 dk | %39,9 |
| %10 pay | %0,8 | %1,1 | %26,7 | 0,00 dk | 0,00 dk | %39,4 |

Ortalama süre MDP 21,8 dk, Dijkstra 22,7 dk. P90: MDP 22,9 dk, Dijkstra 23,6 dk (ortalamanın yalnızca
~1 dk üstünde). Bağımsız yol parçası varsayımı altında belirsizlik pratikte ortadan kalktığı için ana
sonuçlarda korelasyonlu senaryolar kullanılmıştır.

## 3. Sınırlar ve Gözlemler

1. **Korelasyon değeri (0,6) varsayımdır.** Sonuçlar bu değere duyarlıdır (bkz. 2.2 ve 2.3).
   İZBB İZUM verisinden aynı gün içindeki yol hızlarının korelasyonu tahmin edilebilir.
2. **Saatlik profil şehir ortalamasıdır (canlı trafik değildir).** TomTom 2025 İzmir hafta içi saatlik
   değerleri tüm şehir ortalaması araba sürelerinden türetilmiştir; `scripts/calibrate_izum.py` yeniden
   çalıştırılırsa üzerine İZUM kalibrasyonu yazılır (eski değerler `hourly_traffic_izum_backup` altında
   saklanmıştır).
3. **Zaman kovası ayrıklaştırması (5 dk).** Uzun yolculuklar saat sınırını (ör. 17:30 → 18:00/19:00)
   geçerken, 2,5 dakikadan kısa kenarlar Value Iteration'da zaman kovasını ilerletmez; bu nedenle
   MDP'nin `compute_value(start)` tahmini ile sürekli zamanlı değerlendirme arasında fark oluşabilir.
4. **ESHOT 390 GTFS tarifesi.** Resmi ESHOT GTFS `stop_times.txt` verisinde Ege Üniversitesi Hastanesi
   → Kampüs Çıkış arası tek aralık 31–34 dk (hat toplamı 38–41 dk) olarak kayıtlıdır; Moovit'te ~19 dk
   görülmesine karşın ham GTFS verisine elle müdahale edilmemiştir.
5. **Kemer → Kampüs 20 km araba rotası.** Kuş uçuşu ~7,1 km olmasına karşın MDP'nin 19,99 km'lik
   rotayı seçmesi hata değil; 12,47 km İzmir Çevreyolu (`motorway`) + 5,71 km `trunk` üzerinden ışıksız
   ve düşük trafik duyarlılıklı yolla Üst Giriş'e gitmenin, 9,33 km'lik şehir içi Hukuk rotasından zirve
   saatte 2–3 dk daha hızlı çıkmasıdır.
6. **Monte Carlo hatası.** 300 gün ile tek bir yolculuğun geç kalma oranının standart hatası en fazla
   yaklaşık 3 puandır; özet değerler 28 yolculuğun ortalaması olduğu için daha kararlıdır.
7. Hafta sonu, yağmur ve fırtına koşulları bu turda ölçülmedi (`--day`, `--weather` ile ölçülebilir).

## 4. Öneriler (K2 için)

- Çekirdek modele gün düzeyinde bir trafik faktörü eklemek. Böylece ajanın kendisi de "kötü gün"
  riskini görür ve risk kaçınan kararlar verebilir.
- Planlayıcıya varış saati (son giriş saati) parametresi ve geç kalma cezası eklemek. Böylece başarı
  ölçütü doğrudan optimize edilir.

## 5. Yeniden üretme

```bash
python scripts/download_gtfs.py
python scripts/download_izmir_graph.py
python scripts/benchmark_lateness.py --samples 300 --corr 0.6 --csv docs/degerlendirme/araba_korelasyon06.csv
python scripts/benchmark_lateness.py --samples 300 --corr 0   --csv docs/degerlendirme/araba_korelasyon0.csv
python scripts/benchmark_lateness.py --mode transit --samples 300 --corr 0.6 --csv docs/degerlendirme/toplu_tasima_korelasyon06.csv
```

Varsayılan tohum (`--seed 7`) ile sonuçlar aynı veriyle birebir tekrarlanır.
