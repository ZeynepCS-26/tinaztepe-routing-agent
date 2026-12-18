# Değerlendirme: Zirve Saatlerde Geç Kalma (MDP ve Klasik Dijkstra)

Proje planındaki başarı ölçütü: **zirve saatlerde, klasik en kısa yola göre geç kalmada yüzde iyileşme.**
Bu belge ölçümün nasıl yapıldığını, sonuçları ve sınırlarını anlatır. Ölçüm
`scripts/benchmark_lateness.py` ile yapıldı; yolculuk bazında sonuçlar `docs/degerlendirme/` altındaki
CSV dosyalarındadır.

## 1. Yöntem

**Model.** Yol ağı, kampüs kapıları, koridor alt grafı ve gecikme matrisi `core/planner.py` ile aynı
şekilde kurulur. Belirsizlik, `RoutingMDPAgent.get_transition_states_and_probs()` içindeki iki sonuçlu
geçişlerdir: araba için hafif/ağır trafik, toplu taşıma için zamanında/rötarlı sefer. `core/` altındaki
hiçbir dosya değiştirilmedi.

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
konumlarından alınan 14 noktadır (Şirinyer, Buca Belediye, Buca Kooperatif, Adatepe, Evka-1, Kozağaç,
Göksu, Kemer, Üçyol, Konak, Halkapınar, Bornova, Karşıyaka, Gaziemir).

### Gün içi trafik korelasyonu (eklenen varsayım)

Ekibin modelinde her yol parçasının hafif/ağır olması **birbirinden bağımsızdır**. Bir araba yolculuğu
yüzlerce yol parçasından oluştuğu için iyi ve kötü şanslar birbirini götürür ve toplam süre neredeyse
hiç değişmez (araba için P90 ortalamanın yalnızca %2 üstünde). Bu modelde %5 payla kimse geç kalmaz.

Gerçekte ise kötü bir trafik gününde yolların çoğu birlikte yavaşlar. Bunu yansıtmak için
benchmark'a `--corr` seçeneği eklendi (Gauss kopulası). Her yol parçasının hafif/ağır olasılığı ekibin
modelindeki gibi kalır; yalnızca aynı gündeki parçalar birlikte iyi ya da kötü olur.

- `--corr 0`: ekibin modeli olduğu gibi (bağımsız yol parçaları)
- `--corr 0.6`: ana sonuçlarda kullanılan değer. **Bu değer ölçülmüş bir veri değil, varsayımdır.**

## 2. Sonuçlar

### 2.1 Toplu taşıma (korelasyon 0,6; 28 yolculuk × 300 gün)

| Bütçe | Geç kalma MDP | Geç kalma Dijkstra | İyileşme | Ort. gecikme MDP | Ort. gecikme Dijkstra | İyileşme |
|---|---|---|---|---|---|---|
| Pay yok | %40,6 | %42,5 | %4,5 | 2,65 dk | 3,33 dk | %20,4 |
| %5 pay | %34,7 | %38,2 | %9,0 | 1,48 dk | 2,03 dk | %26,8 |
| **%10 pay** | **%18,6** | **%23,4** | **%20,6** | **0,61 dk** | **1,02 dk** | **%39,9** |

Ortalama süre MDP 59,1 dk, Dijkstra 59,8 dk. P90: MDP 66,6 dk, Dijkstra 69,2 dk.

| Saat | Geç kalma (%10 pay) MDP / Dijkstra | Ort. gecikme MDP / Dijkstra |
|---|---|---|
| 08:00 | %15,2 / %22,1 | 0,45 / 0,88 dk |
| 17:30 | %22,0 / %24,8 | 0,77 / 1,16 dk |

28 yolculuğun 23'ünde iki yöntem aynı rotayı seçiyor; iyileşmenin tamamı kalan 5 yolculuktan geliyor:

| Yolculuk | Ortalama MDP / Dijkstra | P90 MDP / Dijkstra | Geç kalma (%10 pay) MDP / Dijkstra |
|---|---|---|---|
| Kozağaç 08:00 | 36,7 / 37,4 dk | 40,3 / 46,4 dk | %0 / %40 |
| Şirinyer 08:00 | 45,5 / 46,2 dk | 50,2 / 55,3 dk | %0 / %39,7 |
| Kemer 17:30 | 74,1 / 79,3 dk | 82,4 / 104,8 dk | %0 / %25 |
| Karşıyaka 08:00 | 102,4 / 108,4 dk | 119,2 / 132,2 dk | %0 / %16,3 |
| Karşıyaka 17:30 | 108,5 / 115,0 dk | 118,7 / 144,7 dk | %0 / %14,3 |

Bu yolculuklarda ajan, rötar olasılığı yüksek aktarmalardan kaçınarak kötü günlerdeki süreyi belirgin
şekilde kısaltıyor.

**Ödünleşim.** Şirinyer ve Kozağaç 08:00'de, pay yokken ve %5 payla MDP'nin geç kalma **oranı**
Dijkstra'dan biraz yüksek (Şirinyer %47,3'e karşı %39,7). Ortalama gecikme ise MDP'de çok daha düşük
(Şirinyer pay yokken 1,9'a karşı 3,6 dk). Ajan beklenen süreyi en aza indirdiği için sık ama küçük
gecikmeyi seyrek ama büyük gecikmeye tercih edebiliyor. Geç kalma oranı doğrudan hedeflenmek
istenirse ödül fonksiyonuna geç kalma cezası eklenmelidir.

### 2.2 Araba (korelasyon 0,6; 20 yolculuk × 300 gün)

| Bütçe | Geç kalma MDP | Geç kalma Dijkstra | İyileşme | Ort. gecikme MDP | Ort. gecikme Dijkstra | İyileşme |
|---|---|---|---|---|---|---|
| Pay yok | %47,9 | %55,4 | %13,6 | 0,39 dk | 0,55 dk | %30,5 |
| **%5 pay** | **%14,0** | **%23,2** | **%39,8** | **0,06 dk** | **0,11 dk** | **%45,2** |
| %10 pay | %1,1 | %1,7 | %36,0 | 0,00 dk | 0,00 dk | %28,5 |

Ortalama süre MDP 21,9 dk, Dijkstra 22,2 dk. P90: MDP 23,4 dk, Dijkstra 23,8 dk.

**Yorum.** Yüzdeler yüksek görünse de mutlak fark küçük: MDP ortalamada yalnızca 0,3 dk kazandırıyor
ve gecikmeler saniyeler düzeyinde. Bütçe dar olduğu için küçük bir ortalama farkı büyük bir yüzdeye
dönüşüyor. 20 yolculuğun 8'inde iki yöntem aynı rotayı seçiyor. Araba sonucu tek başına başarı kanıtı
olarak sunulmamalıdır.

### 2.3 Araba, ekibin modeli olduğu gibi (korelasyon 0)

| Bütçe | Geç kalma MDP | Geç kalma Dijkstra | Ort. gecikme MDP | Ort. gecikme Dijkstra |
|---|---|---|---|---|
| Pay yok | %31,5 | %52,1 | 0,09 dk | 0,16 dk |
| %5 pay | %0,1 | %0,2 | 0,00 dk | 0,00 dk |
| %10 pay | %0,0 | %0,0 | 0,00 dk | 0,00 dk |

P90 ortalamanın yalnızca 0,5 dk üstünde. Bağımsız yol parçası varsayımı altında belirsizlik pratikte
ortadan kalkıyor; bu nedenle ana sonuçlarda korelasyonlu senaryolar kullanıldı.

## 3. Sınırlar

1. **Araba yalnızca Buca yol ağıyla test edildi.** Tam İzmir yol ağı (`izmir_full_drive.graphml`)
   Overpass sunucusu otomatik indirmeyi reddettiği için elde edilemedi. Kemer, Bornova, Karşıyaka ve
   Gaziemir'den başlayan araba yolculukları atlandı. Toplu taşımada 14 noktanın tamamı kullanıldı.
2. **Korelasyon değeri (0,6) varsayımdır.** Sonuçlar bu değere duyarlıdır (bkz. 2.2 ve 2.3).
   İBB İZUM verisinden aynı gün içindeki yol hızlarının korelasyonu tahmin edilebilir.
3. **Bütçe, Dijkstra'nın beklenen süresine göre tanımlandı.** Referans Dijkstra'nın kendi ortalaması
   olduğu için bu seçim MDP'ye avantaj sağlamaz; ancak gerçek bir öğrencinin ayırdığı süre farklı olabilir.
4. **Monte Carlo hatası.** 300 gün ile tek bir yolculuğun geç kalma oranının standart hatası en fazla
   yaklaşık 3 puandır; özet değerler 20–28 yolculuğun ortalaması olduğu için daha kararlıdır.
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

Varsayılan tohum (`--seed 7`) ile sonuçlar aynı veriyle birebir tekrarlanır. Tam İzmir yol ağıyla
çalıştırıldığında araba sonuçları bu belgedekilerden farklı çıkacaktır (atlanan 4 başlangıç noktası
eklenir); belge o sonuçlarla güncellenmelidir.
