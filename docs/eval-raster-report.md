# Ölçüm Altyapısı ve Raster/SINA Değerlendirmesi

**Branch:** `feat/eval-raster` (başlangıçta `git branch --show-current` ile doğrulandı)  
**Tarih:** 2026-12-20  
**Kapsam sınırları:** Tamamen offline çalışıldı; Gemini/API çağrısı yapılmadı, kota kullanılmadı. `lab/static/**`, `lab/views.py`, `lab/graph_svg.py`, `lab/vector_engine.py`, `mobile/**`, `lab/trace.py`, `lab/vision.py` ve `PROJECT_STATUS.md` değiştirilmedi. Harici `...\EE471\tmp` klasöründeki dosyalar yalnızca okundu; tüm yeni çıktılar repodaki git-ignored `tmp/` altına yazıldı. Hiçbir model ağırlığı repoya eklenmedi.

## 1. Offline devre değerlendirme aracı

`tools/eval_circuits.py` tek komutla referans devre graflarına karşı aşağıdakileri raporlar:

- figür yakalama ve abstention oranı (abstention'lar paydada kalır),
- komponent precision / recall (micro ve macro),
- `lab/graph_diff.py` üzerinden permütasyondan bağımsız pin ve net doğruluğu,
- `lab/netcompare.py` üzerinden Netlist Edit Distance (NED),
- ngspice simülasyon yakınsaması (ham çıktı ve referans/nominal değer doldurulmuş varyant ayrı ayrı),
- çalışma süresi.

Referanslar `docs/circuit_reference/cases.json` ve `docs/circuit_reference/graphs/*.json` altında; PDF'ler varsayılan olarak yerel önbellekten (`--pdf-root`) okunur. Referans graflar 7 vektör ve 2 raster vakadan oluşan küçük bir geliştirme setidir; bağımsız blind holdout değildir.

Komut:

```powershell
python -m tools.eval_circuits
```

Bu makinedeki çalıştırma sonucu (`tmp/eval_circuits/results.json`):

| Case | Grup | Yakalandı | Parça ref/found | Precision | Recall | Pin acc | Net acc | NED | Ham sim | Nominal sim | Sn |
| --- | --- | --- | ---: | ---: | ---: | ---: | ---: | ---: | --- | --- | ---: |
| eceg351l-lab3-p1 | vector | evet | 10/10 | 1.000 | 1.000 | 1.000 | 1.000 | 0 | hayır | evet | 1.264 |
| eceg351l-lab3-p2 | vector | evet | 5/4 | 1.000 | 0.800 | 0.800 | 0.500 | 1 | hayır | evet | 0.339 |
| ece354-lab2-p2-fig1 | vector | evet | 4/4 | 1.000 | 1.000 | 1.000 | 1.000 | 0 | hayır | evet | 0.091 |
| ece354-lab2-p2-fig2 | vector | evet | 5/5 | 1.000 | 1.000 | 1.000 | 1.000 | 0 | hayır | hayır | 0.079 |
| ece354-lab2-p2-fig3 | vector | evet | 5/5 | 1.000 | 1.000 | 1.000 | 1.000 | 0 | hayır | hayır | 0.079 |
| physics536-exp13-p1 | vector | evet | 8/8 | 1.000 | 1.000 | 1.000 | 1.000 | 0 | hayır | evet | 0.318 |
| ece3274-power-p1 | vector | evet | 2/2 | 1.000 | 1.000 | 1.000 | 1.000 | 0 | hayır | evet | 0.470 |
| e153-lab10-raster-p1 | raster | hayır | 12/0 | 0.000 | 0.000 | 0.000 | 0.000 | 12 | hayır | hayır | 0.027 |
| e153-lab7-raster-p1 | raster | hayır | 8/0 | 0.000 | 0.000 | 0.000 | 0.000 | 8 | hayır | hayır | 0.016 |

Özet: 9 vaka, figür yakalama **%77.8 (7/9)**, abstention **%22.2 (2/9)**, micro komponent precision **1.000**, recall **0.644**, pin doğruluğu **0.669**, net doğruluğu **0.630**, ortalama/medyan NED **2.33 / 0.00**, ortalama çalışma süresi **0.298 s** (toplam 2.684 s).

Notlar:

- Ham netlistlerde yazılı olmayan değerler `?` olarak kaldığı için olduğu gibi simülasyon **%0.0**; değerler referans/nominal doldurulduğunda yakınsama **%55.6 (5/9)**. Kalan 2 vektör hatası yerleşim/bağlantı eksiğinden (floating `out`/`vb2` ve `vin`) kaynaklanan prob/eksik kaynak sorunlarıdır; 2 raster vakası zaten abstain'dir.
- `eceg351l-lab3-p2` vakasında çıkarıcı 5 referans parçasından 4'ünü buldu (eksik `VEE` besleme kaydı); bu yüzden recall 0.800, NED 1 oldu. Bu sonuç gizlenmedi.
- Referans graflar görsel sayfalar üzerinden elle transkribe edilmiş geliştirme referanslarıdır; genellenebilir doğruluk iddiası değildir.

## 2. Bağımsız graf karşılaştırma modülü

`lab/graph_diff.py` iki `circuit_graph` nesnesini karşılaştırırken:

- komponent ID'lerini, komponent sırasını ve net adlarını yok sayar,
- R/C/L gibi simetrik iki uçlu parçalarda pin yönünü serbest bırakır,
- D/V/I/Q/M/E için polarite/pin rolünü korur,
- komponent eşleştirmeyi küçük devrelerde tam permütasyonla, büyük devrelerde kontrollü yerel aramayla yapar,
- uyuşmayan her pin için `severity: "warning"`, `color: "yellow"`, `code`, `component`, `pin`, `expected`, `actual` ve okunabilir `message` alanlarını içeren düz bir sarı uyarı listesi döndürür
  (`compare_graphs(...)["warnings"]` / `warning_list(...)`).

Unit testler `lab/test_graph_diff.py` içindedir (komponent/net permütasyonu, simetrik pin dönüşü, BJT polarity swap, eksik/fazla parça, value mismatch, boş aday abstention'ı).

## 3. SINA IC modeli: PyTorch vs ONNX ve raster doğruluğu

Model dosyaları yalnızca harici klasörden okundu: `ic.pt` (40,517,349 bayt) ve `ic.onnx` (80,666,718 bayt). Ölçüm `tools/eval_raster.py` ile yeniden üretilebilir; çıktılar `tmp/raster_eval/` altındadır. Kullanılan ortam: Python 3.12, PyTorch 2.16.0+cpu, ONNX Runtime 1.32.0, Ultralytics 8.4.250, OpenCV 5.1.0; görüntüler `pypdfium2` ile 2x render edilip figür kırpımlarına ayrıldı.

### 3.1. PyTorch vs ONNX çıktı eşitliği

Aynı letterbox ön işleme (960x960, RGB, /255) ile ham çıktılar (`[1, 14, 18900]`) karşılaştırıldı. Tespit eşitliği conf=0.25, NMS IoU=0.45 ile aynı sınıf ve IoU≥0.95 eşleştirmesiyle ölçüldü.

| Figür kırpımı | Ham max \|Δ\| | Ham mean \|Δ\| | Cos | PyTorch/ONNX tespit | Eşleşen | Max skor farkı |
| --- | ---: | ---: | ---: | --- | --- | ---: |
| e153-lab10-p1 (`newlab/3.pdf` p1) | 0.000793 | 6.04e-06 | 1.000000 | 12 / 12 | 12/12 | 0.000000 |
| e153-lab7-p1 (`newlab/5.pdf` p1) | 0.000854 | 6.17e-06 | 1.000000 | 9 / 9 | 9/9 | 0.000000 |
| eng100-lab5-p1 (`hold/1.pdf` p1) | 0.001678 | 6.69e-06 | 1.000000 | 5 / 5 | 5/5 | 0.000000 |
| ee3101-lab-p3 (`blind/2.pdf` p3) | 0.001328 | 6.77e-06 | 1.000000 | 4 / 4 | 4/4 | 0.000000 |

Tüm kırpımlarda şekil aynı; maksimum ham fark **0.001678**, ortalama fark **6.42e-06**, minimum kosinüs **1.0**. Tespit düzeyinde 30/30 kutu/sınıf eşleşti. Bu, sayısal çıkarım eşitliğini gösterir; model doğruluğunu tek başına kanıtlamaz.

### 3.2. Sınıf ve konum doğruluğu

Küçük bir geliştirme setinde 4 raster figür için 30 bileşen kutusu elle etiketlendi (`docs/raster_reference/annotations.json`; normalize kırpım koordinatları). Bu set bağımsız blind test değildir ve etiketler az sayıda geliştirme örneğidir; sonuçlar genellenebilirlik iddiası taşımaz.

| Backend | Precision | Recall | F1 | mAP50 | Ortalama eşleşen IoU | TP/FP/FN |
| --- | ---: | ---: | ---: | ---: | ---: | --- |
| SINA IC PyTorch | 1.000 | 1.000 | 1.000 | 1.000 | 0.943 | 30/0/0 |
| SINA IC ONNX | 1.000 | 1.000 | 1.000 | 1.000 | 0.943 | 30/0/0 |
| Mevcut `lab/symbols.pt` | 0.000 | 0.000 | 0.000 | 0.000 | 0.000 | 0/16/30 |

SINA sınıf bazında: Resistor 12/12, Capacitor 2/2, Diode 2/2, GND 5/5, Op-Amp 1/1, Transistor_BJT 6/6, Transistor_MOSFET 2/2 (tümünde precision=recall=1.0). Figür bazında ortalama IoU: `e153-lab10-p1` 0.918, `e153-lab7-p1` 0.959, `eng100-lab5-p1` 0.959, `ee3101-lab-p3` 0.966.

Sınırlılık: SINA yalnızca sembol sınıfı ve konumu verir; kablo bağlantısı, pin yönü veya netlist üretmez. Bu nedenle raster sayfalarda bileşen tespiti ölçülebilir katkı sağlar, ancak tam devre çıkarımı hâlâ inceleme/bağlantı çözümü gerektirir. `tools/eval_circuits.py` raster referanslarında `local_handout` hâlâ dürüstçe abstain etmektedir (2/9 abstention).

### 3.3. Opsiyonel `lab/detector.py` entegrasyonu

SINA'nın mevcut `lab/symbols.pt` karşısında aynı kırpımlarda 30/30 vs 0/30 doğru sınıf+konum üretmesi ölçülebilir bir katkıdır. Bu nedenle `lab/detector.py`'ye opt-in bir backend eklendi:

- `SCOPESENSE_SINA_MODEL` ortam değişkeni yerel bir SINA `.pt` veya `.onnx` dosyasına işaret ederse SINA kullanılır; varsayılan davranış değişmez.
- Model yoksa, okunamazsa veya çıkarım hata verirse sessizce mevcut `symbols.pt` dedektörüne, o da yoksa/hata verirse boş listeye düşülür. İstisna dışarı sızmaz.
- SINA sınıfları proje sınıf adlarına eşlenir; kutular normalize `xyxy` olarak döner. Ağırlık dosyası repoya konmaz.
- `lab/test_detector.py`: eksik model, bozuk model hatası, SINA yokken/hatalıyken fallback, yapılandırılmış SINA'nın önceliği ve sınıf eşleme testleri eklendi.

SINA entegrasyonu yalnızca sembol konumlama katkısı sağlar; tam netlist/wiring doğruluğu bu raporda ölçülmedi ve iddia edilmiyor.

## 4. Netlistify bulguları ve üretim dışı bırakma

Netlistify kaynak ağacında repo düzeyinde lisans dosyası yoktur; yalnızca `Visualizer/LICENSE` (üçüncü taraf görselleştirici lisansı) bulunmaktadır. Lisans belirsizliği nedeniyle Netlistify üretim koduna (`lab/` veya `tools/` çıktı hattı) alınmadı.

Harici klasördeki deneme dosyası `netlistify.pth` (686,971,579 bayt) ve seçilmiş `lines.pth` (184,611,802 bayt) yalnızca yerel deneme amacıyla orada bırakıldı; repoya kopyalanmadı. Mevcut yerel deneme betiği `netprobe.py` yalnızca SINA kutularıyla renklendirilmiş kırpımlarda 50x50 çizgi-pair maskesi üretiyordu; bağımsız referans graflara karşı uçtan uca netlist doğruluğu veya NED ölçülmedi. Bu nedenle Netlistify için ölçülebilir üretim katkısı iddia edilmiyor; gelecekte lisans netleşirse ayrı ve ölçümlü bir deney olarak değerlendirilmelidir.

## 5. Doğrulama komutları

```powershell
python -m ruff check .
python manage.py test --noinput
python -m tools.eval_circuits
python -m tools.eval_raster
```

Test sunucusu gerekmedi; port 8482 kullanılmadı. Gemini API çağrısı yapılmadı; `main` branch'ine dokunulmadı.
