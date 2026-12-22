# Değerlendirme: Zirve Saatlerde Geç Kalma (MDP ve Klasik Dijkstra)

Proje planındaki başarı ölçütü: **zirve saatlerde, klasik en kısa yola göre geç kalmada yüzde iyileşme.**
Bu belge ölçümün nasıl yapıldığını, sonuçları ve sınırlarını anlatır. Ölçüm
`scripts/benchmark_lateness.py` ile yapıldı; yolculuk bazında sonuçlar `docs/degerlendirme/` altındaki
CSV dosyalarındadır.

## 1. Yöntem

**Model.** Yol ağı, kampüs kapıları (`attach_campus_goal`), koridor alt grafı ve gecikme matrisi
`core/planner.py` ile birebir aynı şekilde kurulur. Belirsizlik,
`RoutingMDPAgent.get_transition_states_and_probs()` içindeki iki sonuçlu geçişlerdir:

- **Araba (`DRIVE`):** trafik çarpanı `m(t)` için hafif (`0,85m`) / ağır (`1,4m`) sıkışıklık.
- **Toplu taşıma — biniş/aktarma ve raylı araç içi:** sefer zamanında (`1 - r`) veya rötarlı (`r`),
  rötarda bekleme süresi `2,5` kat artar.
- **Toplu taşıma — ESHOT araç içi:** GTFS tarifesi ortalama trafiği kısmen içerdiğinden araç içi
  süre günlük ortalamaya göre ölçekli çarpanla (`m_rel = m(t) / günlük_ortalama_m`) hafif/ağır
  trafik dallarına ayrılır; raylı sistemler (İZBAN, Metro, Tramvay) karayolu trafiğinden etkilenmez.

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
| Pay yok | %42,2 | %47,1 | %10,4 | 3,68 dk | 4,79 dk | %23,3 |
| %5 pay | %33,0 | %38,0 | %13,0 | 2,43 dk | 3,31 dk | %26,6 |
| **%10 pay** | **%23,0** | **%28,2** | **%18,6** | **1,57 dk** | **2,22 dk** | **%29,2** |

Ortalama süre MDP 68,0 dk, Dijkstra 69,6 dk. P90: MDP 82,8 dk, Dijkstra 86,0 dk.

| Saat | Geç kalma (%10 pay) MDP / Dijkstra | Ort. gecikme MDP / Dijkstra |
|---|---|---|
| 08:00 | %22,6 / %27,7 | 1,51 / 2,18 dk |
| 17:30 | %23,3 / %28,7 | 1,63 / 2,25 dk |

28 yolculuğun 18'inde iki yöntem aynı rotayı seçiyor; fark kalan 10 yolculuktan geliyor:

| Yolculuk | Ortalama MDP / Dijkstra | P90 MDP / Dijkstra | Kapı (MDP / Dijk) | Geç kalma (%10 pay) MDP / Dijkstra |
|---|---|---|---|---|
| Şirinyer Aktarma 08:00 | 55,1 / 56,2 dk | 67,4 / 71,4 dk | hukuk / hukuk | %23,3 / %28,3 |
| Evka-1 08:00 | 76,9 / 77,5 dk | 92,2 / 96,2 dk | hukuk / hukuk | %20,7 / %27,0 |
| Göksu 08:00 | 61,4 / 65,2 dk | 69,9 / 82,6 dk | hukuk / hukuk | %5,3 / %34,7 |
| Konak 08:00 | 76,2 / 75,9 dk | 89,0 / 88,6 dk | hukuk / hukuk | %22,0 / %21,3 |
| Karşıyaka 08:00 | 104,1 / 109,6 dk | 122,6 / 132,4 dk | hukuk / ust | %11,3 / %25,3 |
| Gaziemir 08:00 | 97,6 / 105,5 dk | 116,1 / 127,7 dk | hukuk / hukuk | %10,3 / %27,7 |
| Evka-1 17:30 | 76,9 / 76,9 dk | 92,6 / 93,5 dk | hukuk / hukuk | %31,3 / %28,0 |
| Göksu 17:30 | 61,2 / 68,5 dk | 70,8 / 87,5 dk | hukuk / hukuk | %1,0 / %42,7 |
| Karşıyaka 17:30 | 112,0 / 120,0 dk | 131,8 / 143,5 dk | hukuk / ust | %10,0 / %25,0 |
| Gaziemir 17:30 | 100,9 / 111,2 dk | 115,4 / 132,1 dk | hukuk / hukuk | %4,0 / %26,7 |

Zirve saatlerde ESHOT araç içi süreleri karayolu trafiğinden etkilendiği için MDP ajanı, özellikle
Gaziemir ve Karşıyaka gibi uzun koridorlarda trafiğe takılan otobüsler yerine İZBAN + kısa otobüs
bağlantısına veya daha az riskli hatlara (Göksu'da 353 yerine 171) yöneliyor.

**Ödünleşim ve ayrıklaştırma etkisi.** Konak 08:00'de (76,2'ye karşı 75,9 dk; geç kalma %22,0'a karşı
%21,3) ve Evka-1 17:30'da (geç kalma %31,3'e karşı %28,0) MDP hafifçe geride kalmaktadır. Bunun iki
nedeni vardır: (1) Value Iteration'daki 5 dakikalık zaman kovası (`TIME_BUCKET_MIN = 5`) kısa durak
aralıklarında saat sınırı geçişini geciktirebilmekte; (2) ajan geç kalma oranını değil beklenen süreyi
minimize etmektedir.

### 2.2 Araba (korelasyon 0,6; tam İzmir, 28 yolculuk × 300 gün)

| Bütçe | Geç kalma MDP | Geç kalma Dijkstra | İyileşme | Ort. gecikme MDP | Ort. gecikme Dijkstra | İyileşme |
|---|---|---|---|---|---|---|
| Pay yok | %35,3 | %46,1 | %23,4 | 0,56 dk | 0,92 dk | %39,4 |
| %5 pay | %22,1 | %30,7 | %28,2 | 0,28 dk | 0,50 dk | %45,0 |
| **%10 pay** | **%11,7** | **%18,9** | **%37,9** | **0,11 dk** | **0,23 dk** | **%51,1** |

Ortalama süre MDP 21,1 dk, Dijkstra 21,9 dk. P90: MDP 24,1 dk, Dijkstra 25,2 dk.

**Yorum.** Tam İzmir yol ağıyla Kemer, Üçyol, Konak ve Göksu gibi noktalarda MDP'nin çevreyolu +
Üst Giriş'i seçmesi (Dijkstra'nın trafiksiz sürede Hukuk kapısına gitmesine karşı) 2–3 dakikalık gerçek
farklar yaratıyor (ör. Konak 08:00: 34,8'e karşı 37,7 dk; Üçyol 17:30: 32,6'ya karşı 35,6 dk). Buna
karşın 28 yolculuğun genel ortalamasında fark 0,8 dk düzeyindedir ve 6 yolculukta iki yöntem aynı rotayı
seçer. Bütçe dar olduğu için küçük ortalama farkları yüksek yüzde iyileşmeler üretmektedir.

### 2.3 Araba, ekibin modeli olduğu gibi (korelasyon 0; tam İzmir, 28 yolculuk)

| Bütçe | Geç kalma MDP | Geç kalma Dijkstra | İyileşme | Ort. gecikme MDP | Ort. gecikme Dijkstra | İyileşme |
|---|---|---|---|---|---|---|
| Pay yok | %26,2 | %48,8 | %46,4 | 0,14 dk | 0,28 dk | %50,4 |
| %5 pay | %4,5 | %7,2 | %37,1 | 0,02 dk | 0,04 dk | %39,1 |
| %10 pay | %0,8 | %1,1 | %27,2 | 0,00 dk | 0,00 dk | %37,5 |

Ortalama süre MDP 21,0 dk, Dijkstra 21,8 dk. P90: MDP 22,1 dk, Dijkstra 22,8 dk (ortalamanın yalnızca
~1 dk üstünde). Bağımsız yol parçası varsayımı altında belirsizlik pratikte ortadan kalktığı için ana
sonuçlarda korelasyonlu senaryolar kullanılmıştır.

## 3. Sınırlar

1. **Korelasyon değeri (0,6) varsayımdır.** Sonuçlar bu değere duyarlıdır (bkz. 2.2 ve 2.3).
   İZBB İZUM verisinden aynı gün içindeki yol hızlarının korelasyonu tahmin edilebilir.
2. **Zaman kovası ayrıklaştırması (5 dk).** Uzun yolculuklar saat sınırını (ör. 08:00 → 09:00)
   geçerken, 2,5 dakikadan kısa kenarlar Value Iteration'da zaman kovasını ilerletmez; bu nedenle
   MDP'nin `compute_value(start)` tahmini ile sürekli zamanlı değerlendirme arasında nadiren
   0,1–1,0 dk'lık fark oluşabilir.
3. **Bütçe, Dijkstra'nın beklenen süresine göre tanımlandı.** Referans Dijkstra'nın kendi ortalaması
   olduğu için bu seçim MDP'ye avantaj sağlamaz; ancak gerçek bir öğrencinin ayırdığı süre farklı olabilir.
4. **Monte Carlo hatası.** 300 gün ile tek bir yolculuğun geç kalma oranının standart hatası en fazla
   yaklaşık 3 puandır; özet değerler 28 yolculuğun ortalaması olduğu için daha kararlıdır.
5. Hafta sonu, yağmur ve fırtına koşulları bu turda ölçülmedi (`--day`, `--weather` ile ölçülebilir).

## 4. Öneriler (K2 için)

- Çekirdek modele gün düzeyinde bir trafik faktörü eklemek. Böylece ajanın kendisi de "kötü gün"
  riskini görür ve risk kaçınan kararlar verebilir.
- Planlayıcıya varış saati (son giriş saati) parametresi ve geç kalma cezası eklemek. Böylece başarı
  ölçütü doğrudan optimize edilir; 2.1'deki ödünleşim ortadan kalkar.

## 5. Yeniden üretme

```bash
python scripts/download_gtfs.py
python scripts/download_izmir_graph.py
python scripts/benchmark_lateness.py --samples 300 --corr 0.6 --csv docs/degerlendirme/araba_korelasyon06.csv
python scripts/benchmark_lateness.py --samples 300 --corr 0   --csv docs/degerlendirme/araba_korelasyon0.csv
python scripts/benchmark_lateness.py --mode transit --samples 300 --corr 0.6 --csv docs/degerlendirme/toplu_tasima_korelasyon06.csv
```

Varsayılan tohum (`--seed 7`) ile sonuçlar aynı veriyle birebir tekrarlanır.
