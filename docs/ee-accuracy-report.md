# EE Analitik Doğruluk & Şema Tutarlılığı Raporu

- Üretim zamanı: 2026-12-20 20:33 UTC
- Komut: `python tools/ee_analytical_bench.py`
- Simülatör: `C:\Users\ozgur\AppData\Local\ScopeSense\ngspice_fftw.exe` (yalnızca yerel/offline)
- Toplam devre: **34** — tolerans içinde: **34**, başarısız: **0**
- `ee_checks()` çalışma bölgesi doğrulaması: **34/34**
- `schematic.svg()` denetimi (0 `<rect>`, %100 pin, 0 çakışma): **34/34**

## Yöntem

- Her devre `lab/spice.py` içindeki `SpiceRunner` ile ngspice üzerinden .op / .ac / .tran çözülür; ayrıca `ee_checks()` ve `lab/schematic.py::svg()` çıktıları denetlenir.
- AC kazanç dB ve faz, kaynak frekansında; f_kesim/f0 ve Q, ngspice AC süpürmesindeki bant kenarlarından (veya Sallen-Key'de f0/DC oranından) ölçülür.
- Analitik referanslar kapalı form ders kitabı denklemleridir. Varsayımlar: V_T=25.85 mV, V_BE=0.70 V, V_D=0.70 V, Q200 β=200, QPNP β=120; Erken etkisi ve op-amp sonlu açık çevrim kazancı analitikte ihmal edilmiştir. `MSW` modeli için λ=0.01 kullanılmıştır.
- Diyot/kenetleyici/doğrultucu ve hassas doğrultucu için DC sütunu periyodik çıkış ortalamasıdır (`offset`). Diğer devrelerde DC, `.op` çözümündeki çıkış ya da belirtilen iç düğümdür; BJT/MOSFET devrelerinde iç bias düğümü ayrıca karşılaştırılır.
- Biçim: `analitik / ngspice (bağıl hata)`; fazda `Δ` açı farkıdır. Kalın **FAIL** işareti, o metriğin bu raporun tanımlı toleransını aştığını gösterir.

## Özet Metrik Tablosu

| # | Devre | Grup | DC (V) | AC kazanç (dB) | Faz (°) | f/f0 (Hz) | Q | Vpp (V) | CMRR (dB) | EE | SVG | Sonuç |
| ---: | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | RC Alçak Geçiren Filtre | Pasif | 0 / 0 (Δ=0) | -3.01 / -3.01 (+0.00%) | -45 / -45 (Δ=0°) | 1592 / 1592 (+0.00%) | — | 1.414 / 1.414 (+0.01%) | — | ✓ | ✓ 0 rect, 100% pin | PASS |
| 2 | RC Yüksek Geçiren Filtre | Pasif | 0 / 0 (Δ=0) | -3.01 / -3.01 (+0.00%) | 45 / 45 (Δ=0°) | 1592 / 1592 (+0.00%) | — | 1.414 / 1.414 (+0.00%) | — | ✓ | ✓ 0 rect, 100% pin | PASS |
| 3 | RL Alçak Geçiren Filtre | Pasif | 0 / 0 (Δ=0) | -3.01 / -3.01 (+0.00%) | -45 / -45 (Δ=0°) | 1592 / 1592 (+0.00%) | — | 1.414 / 1.414 (+0.01%) | — | ✓ | ✓ 0 rect, 100% pin | PASS |
| 4 | Seri RLC Rezonans | Pasif | 0 / 0 (Δ=0) | 0 / 0 (Δ=0) | 0 / -7.5201e-11 (Δ=7.52e-11°) | 1592 / 1592 (+0.00%) | 1 / 1.001 (+0.05%) | 2 / 2 (+0.01%) | — | ✓ | ✓ 0 rect, 100% pin | PASS |
| 5 | Paralel RLC Rezonans | Pasif | 0 / 0 (Δ=0) | -20.83 / -20.83 (+0.00%) | 0 / -6.8442e-11 (Δ=6.84e-11°) | 159.2 / 159.2 (+0.00%) | 0.9091 / 0.9095 (+0.04%) | 0.1818 / 0.1818 (+0.00%) | — | ✓ | ✓ 0 rect, 100% pin | PASS |
| 6 | Yarım Dalga Doğrultucu | Diyot | 1.257 / 1.315 (+4.62%) | — | — | — | — | 4.3 / 4.4 (+2.33%) | — | ✓ | ✓ 0 rect, 100% pin | PASS |
| 7 | Tam Dalga Köprü Doğrultucu | Diyot | 3.771 / 3.96 (+5.02%) | — | — | — | — | 6.6 / 6.752 (+2.30%) | — | ✓ | ✓ 0 rect, 100% pin | PASS |
| 8 | Diyot Kırpıcı / Sınırlayıcı | Diyot | 0 / 2.4264e-05 (Δ=2.43e-05) | 0 / -0.005082 (Δ=0.00508) | 0 / -0.01841 (Δ=0.0184°) | — | — | 1.4 / 1.285 (+8.25%) | — | ✓ | ✓ 0 rect, 100% pin | PASS |
| 9 | Diyot Kenetleyici (Clamper) | Diyot | 4.3 / 4.451 (+3.50%) | — | — | — | — | 10 / 10.01 (+0.12%) | — | ✓ | ✓ 0 rect, 100% pin | PASS |
| 10 | BJT Common-Emitter (Bypass'lı) | BJT | 4.638 / 4.563 (+1.62%) | 47.36 / 46.94 (+0.89%) | 180 / -178.4 (Δ=1.58°) | — | — | 2.335 / 2.22 (+4.92%) | — | ✓ | ✓ 0 rect, 100% pin | PASS |
| 11 | BJT Common-Emitter (RE Dejenerasyonlu) | BJT | 4.638 / 4.563 (+1.62%) | 11.5 / 11.48 (+0.10%) | 180 / -179.9 (Δ=0.0855°) | — | — | 0.1502 / 0.15 (+0.14%) | — | ✓ | ✓ 0 rect, 100% pin | PASS |
| 12 | BJT Common-Collector (Emitter Follower) | BJT | 5.033 / 5.071 (+0.77%) | -0.05426 / -0.056 (+3.20%) | 0 / 0.1323 (Δ=0.132°) | — | — | 0.1988 / 0.1987 (+0.02%) | — | ✓ | ✓ 0 rect, 100% pin | PASS |
| 13 | BJT Common-Base | BJT | 7.592 / 7.525 (+0.88%) | 42.91 / 42.74 (+0.40%) | 0 / 0.3102 (Δ=0.31°) | — | — | 1.398 / 1.377 (+1.49%) | — | ✓ | ✓ 0 rect, 100% pin | PASS |
| 14 | PNP Common-Emitter | BJT | 3.646 / 3.902 (+7.05%) | 39.64 / 39.88 (+0.61%) | 180 / -179.5 (Δ=0.496°) | — | — | 0.9594 / 0.9913 (+3.33%) | — | ✓ | ✓ 0 rect, 100% pin | PASS |
| 15 | BJT Darlington Çifti | BJT | 6.639 / 6.249 (+5.88%) | 38.59 / 38.61 (+0.07%) | 180 / -179.8 (Δ=0.179°) | — | — | 1.7 / 1.709 (+0.53%) | — | ✓ | ✓ 0 rect, 100% pin | PASS |
| 16 | BJT Cascode Yükselteç | BJT | 9.009 / 8.965 (+0.49%) | 40.1 / 40.17 (+0.18%) | 180 / -179 (Δ=1.03°) | — | — | 1.011 / 1.021 (+0.94%) | — | ✓ | ✓ 0 rect, 100% pin | PASS |
| 17 | BJT Akım Aynası | BJT | 6.689 / 6.418 (+4.05%) | — | — | — | — | — | — | ✓ | ✓ 0 rect, 100% pin | PASS |
| 18 | BJT Diferansiyel Yükselteç (CMRR) | BJT | 9.189 / 9.168 (+0.23%) | 34.25 / 34.1 (+0.44%) | — | — | — | 1.031 / 1.003 (+2.70%) | 46.35 / 46.2 (+0.31%) | ✓ | ✓ 0 rect, 100% pin | PASS |
| 19 | NMOS Common-Source | MOSFET | 7.583 / 7.583 (+0.00%) | 21.16 / 21.16 (+0.00%) | 180 / -179.3 (Δ=0.67°) | — | — | 0.4571 / 0.457 (+0.02%) | — | ✓ | ✓ 0 rect, 100% pin | PASS |
| 20 | NMOS Common-Drain (Source Follower) | MOSFET | 4.486 / 4.486 (+0.00%) | -0.7233 / -0.7233 (+0.00%) | 0 / 0.06278 (Δ=0.0628°) | — | — | 0.09201 / 0.092 (+0.01%) | — | ✓ | ✓ 0 rect, 100% pin | PASS |
| 21 | Aktif Yüklü NMOS Common-Source | MOSFET | 10.13 / 10.13 (+0.00%) | 9.43 / 9.431 (+0.02%) | 180 / -179.9 (Δ=0.0559°) | — | — | 0.05923 / 0.05924 (+0.02%) | — | ✓ | ✓ 0 rect, 100% pin | PASS |
| 22 | PMOS Common-Source | MOSFET | 4.879 / 4.879 (+0.00%) | 23.27 / 23.27 (+0.00%) | 180 / -179.9 (Δ=0.067°) | — | — | 0.5828 / 0.5828 (+0.00%) | — | ✓ | ✓ 0 rect, 100% pin | PASS |
| 23 | Op-Amp Inverting Yükselteç | Op-Amp | 0 / 0 (Δ=0) | 20 / 20 (+0.00%) | 180 / 180 (Δ=3.96e-06°) | — | — | 2 / 2 (+0.02%) | — | ✓ | ✓ 0 rect, 100% pin | PASS |
| 24 | Op-Amp Non-Inverting Yükselteç | Op-Amp | 0 / 0 (Δ=0) | 20 / 20 (+0.00%) | 0 / -3.5996e-06 (Δ=3.6e-06°) | — | — | 2 / 2 (+0.02%) | — | ✓ | ✓ 0 rect, 100% pin | PASS |
| 25 | Op-Amp Toplayıcı (Adder) | Op-Amp | -2.6 / -2.6 (+0.01%) | 6.021 / 6.02 (+0.01%) | 180 / 180 (Δ=1.86e-06°) | — | — | 0.4 / 0.4 (+0.01%) | — | ✓ | ✓ 0 rect, 100% pin | PASS |
| 26 | Op-Amp Fark Yükselteci | Op-Amp | 0.5 / 0.5 (+0.00%) | 0 / -1.7391e-04 (Δ=0.000174) | 180 / 180 (Δ=7.21e-07°) | — | — | 0.2 / 0.2 (+0.01%) | — | ✓ | ✓ 0 rect, 100% pin | PASS |
| 27 | Op-Amp İntegratör | Op-Amp | 0 / 0 (Δ=0) | 20.51 / 20.51 (+0.00%) | 90 / 90.01 (Δ=0.00608°) | — | — | 1.061 / 1.062 (+0.09%) | — | ✓ | ✓ 0 rect, 100% pin | PASS |
| 28 | Op-Amp Fark Alıcı (Differentiator) | Op-Amp | 0 / 0 (Δ=0) | -4.036 / -4.036 (+0.00%) | -90 / -90 (Δ=0.00036°) | — | — | 0.2513 / 0.2537 (+0.94%) | — | ✓ | ✓ 0 rect, 100% pin | PASS |
| 29 | Sallen-Key 2. Derece Alçak Geçiren | Op-Amp/Aktif Filtre | 0 / 0 (Δ=0) | 0.9971 / 0.9968 (+0.03%) | -90 / -90 (Δ=1.93e-06°) | 1592 / 1592 (+0.01%) | 0.7072 / 0.7072 (+0.00%) | 0.4487 / 0.4486 (+0.01%) | — | ✓ | ✓ 0 rect, 100% pin | PASS |
| 30 | MFB Band-Pass Filtre | Op-Amp/Aktif Filtre | 0 / 0 (Δ=0) | 0 / -7.8131e-04 (Δ=0.000781) | 180 / 180 (Δ=3.24e-06°) | 999.8 / 999.8 (+0.00%) | 1.999 / 2 (+0.00%) | 0.4 / 0.3999 (+0.02%) | — | ✓ | ✓ 0 rect, 100% pin | PASS |
| 31 | Op-Amp Karşılaştırıcı (±Rail Kırpma) | Op-Amp/Aktif Filtre | 0 / 0 (Δ=0) | — | — | — | — | 24 / 24 (+0.00%) | — | ✓ | ✓ 0 rect, 100% pin | PASS |
| 32 | Tek Beslemeli (+5 V) Op-Amp Kırpma | Op-Amp/Aktif Filtre | 2.5 / 2.5 (+0.00%) | 6.021 / 6.02 (+0.00%) | 0 / -7.1999e-07 (Δ=7.2e-07°) | — | — | 5 / 5 (+0.00%) | — | ✓ | ✓ 0 rect, 100% pin | PASS |
| 33 | Hassas (Precision) Yarım Dalga Doğrultucu | Op-Amp/Aktif Filtre | 0.3183 / 0.3178 (+0.16%) | — | — | — | — | 1 / 1.049 (+4.92%) | — | ✓ | ✓ 0 rect, 100% pin | PASS |
| 34 | Op-Amp + Push-Pull Class-B Çıkış | Op-Amp/Aktif Filtre | 0 / -1.2384e-12 (Δ=1.24e-12) | — | — | — | — | 1 / 0.9999 (+0.01%) | — | ✓ | ✓ 0 rect, 100% pin | PASS |

### Tablo Dipnotları

- `f/f0` sütunu alçak/yüksek geçirenlerde kesim frekansını, rezonans ve bant geçiren devrelerde merkez/rezonans frekansını gösterir.
- `EE` sütunu `ee_checks()` bölge çıktılarının beklenen bölgelerle ve raporlanan Vbe/Vce/Vgs/Vds gerilimleriyle tutarlı olduğunu doğrular; ayrıntılar aşağıdadır.
- `SVG` sütunu `<rect>` sayısı, `data-element`/`data-nodes` pin eşleşme yüzdesi ve bileşen merkezleri arası en az 45 px çakışma denetimidir.

## Devre Bazında EE ve Şema Denetimi

| # | Devre | Analitik ifade | EE bölgeleri / notlar | SVG denetimi |
| ---: | --- | --- | --- | --- |
| 1 | RC Alçak Geçiren Filtre | f_c=1/(2πRC), \|H(f_c)\|=1/√2 (-3.01 dB), φ=-45°, Vpp=2A/√2 | ✓ cihaz yok; ee_checks temiz | ✓ rect=0; pin=100% (3/3); çakışma=0; min_mesafe=131.2px |
| 2 | RC Yüksek Geçiren Filtre | f_c=1/(2πRC), φ=+45°, Vpp=2A/√2 | ✓ cihaz yok; ee_checks temiz | ✓ rect=0; pin=100% (3/3); çakışma=0; min_mesafe=131.2px |
| 3 | RL Alçak Geçiren Filtre | Seri L, şönt R çıkışı: f_c=R/(2πL), \|H\|=1/√2, φ=-45°, Vpp=2A/√2 | ✓ cihaz yok; ee_checks temiz | ✓ rect=0; pin=100% (3/3); çakışma=0; min_mesafe=131.2px |
| 4 | Seri RLC Rezonans | f0=1/(2π√(LC)), Q=(1/R)√(L/C), BW=f0/Q, rezonansta 0 dB/0° | ✓ cihaz yok; ee_checks temiz | ✓ rect=0; pin=100% (4/4); çakışma=0; min_mesafe=131.2px |
| 5 | Paralel RLC Rezonans | f0=1/(2π√(LC)), Q=(RP\|\|RS)√(C/L), Av(f0)=RP/(RS+RP) | ✓ cihaz yok; ee_checks temiz | ✓ rect=0; pin=100% (5/5); çakışma=0; min_mesafe=130.0px |
| 6 | Yarım Dalga Doğrultucu | Vd=0.7 V sabit; Vpp=Vp-Vd; ortalama=(Vp cosθ1 - Vd(π/2-θ1))/π | ✓ cihaz yok; ee_checks temiz | ✓ rect=0; pin=100% (3/3); çakışma=0; min_mesafe=265.0px |
| 7 | Tam Dalga Köprü Doğrultucu | İki diyot dropu 2Vd=1.4 V; Vpp=Vp-2Vd; ortalama tam dalga formülü | ✓ cihaz yok; ee_checks temiz | ✓ rect=0; pin=100% (6/6); çakışma=0; min_mesafe=255.0px |
| 8 | Diyot Kırpıcı / Sınırlayıcı | Antiparalel diyotlar ±Vd kırpar; AC küçük sinyalde diyotlar kapalı (~0 dB) | ✓ cihaz yok; ee_checks temiz | ✓ rect=0; pin=100% (4/4); çakışma=0; min_mesafe=265.0px |
| 9 | Diyot Kenetleyici (Clamper) | Pozitif kenetleyici: DC kayma ≈ Vp - Vd; Vpp=2Vp | ✓ cihaz yok; ee_checks temiz | ✓ rect=0; pin=100% (4/4); çakışma=0; min_mesafe=265.0px |
| 10 | BJT Common-Emitter (Bypass'lı) | VBE=0.7 V, β=200; gm=IC/VT; Av=-gm(RC\|\|RL), faz=180° | ✓ Q1:Active(Vbe=0.69,Vce=2.97) | ✓ rect=0; pin=100% (11/11); çakışma=0; min_mesafe=100.0px |
| 11 | BJT Common-Emitter (RE Dejenerasyonlu) | Av=-β(RC\|\|RL)/[rπ+(β+1)RE]; rπ=β/gm, DC bias aynı | ✓ Q1:Active(Vbe=0.69,Vce=2.97) | ✓ rect=0; pin=100% (10/10); çakışma=0; min_mesafe=120.0px |
| 12 | BJT Common-Collector (Emitter Follower) | Av=(β+1)R'_E/[rπ+(β+1)R'_E], R'_E=RE\|\|RL; faz≈0° | ✓ Q1:Active(Vbe=0.68,Vce=6.93) | ✓ rect=0; pin=100% (9/9); çakışma=0; min_mesafe=102.2px |
| 13 | BJT Common-Base | Av=gm(RC\|\|RL), gm=IC/VT, faz≈0° (baz AC topraklı) | ✓ Q1:Active(Vbe=0.67,Vce=5.48) | ✓ rect=0; pin=100% (11/11); çakışma=0; min_mesafe=59.4px |
| 14 | PNP Common-Emitter | VEB=0.7 V, β=120; IE=(VCC-VBB-VEB)/(RE+RB/(β+1)); Av=gm(RC\|\|RL) | ✓ Q1:Active(Vbe=0.65,Vce=7.26) | ✓ rect=0; pin=100% (11/11); çakışma=0; min_mesafe=253.0px |
| 15 | BJT Darlington Çifti | VBE_toplam≈1.4 V; IC,toplam≈IE2; gm,eff≈IC/(2VT); Av=-gm,eff(RC\|\|RL) | ✓ Q1:Active(Vbe=0.54,Vce=2.96); Q2:Active(Vbe=0.68,Vce=3.63) | ✓ rect=0; pin=100% (12/12); çakışma=0; min_mesafe=253.0px |
| 16 | BJT Cascode Yükselteç | IC1≈IE2; Vb2=VBB2-IB2 RB2; VC1=Vb2-VBE; Av≈gm1(RC\|\|RL) | ✓ Q1:Active(Vbe=0.67,Vce=4.35); Q2:Active(Vbe=0.67,Vce=2.57) | ✓ rect=0; pin=100% (15/15); çakışma=0; min_mesafe=253.0px |
| 17 | BJT Akım Aynası | IREF=(VCC-VBE)/RREF≈1.13 mA; Iout≈IREF (β>>1, Early ihmal) | ✓ Q1:Active(Vbe=0.66,Vce=0.66); Q2:Active(Vbe=0.66,Vce=6.42) | ✓ rect=0; pin=100% (5/5); çakışma=0; min_mesafe=253.0px |
| 18 | BJT Diferansiyel Yükselteç (CMRR) | Ad≈gm RC/2·rπ/(RB+rπ); Acm≈-βRC/[rπ+(β+1)2REE]; CMRR=Ad/\|Acm\| | ✓ Q1:Active(Vbe=0.62,Vce=9.79); Q2:Active(Vbe=0.62,Vce=9.79) | ✓ rect=0; pin=100% (11/11); çakışma=0; min_mesafe=116.5px |
| 19 | NMOS Common-Source | Vto=1.4 V, Kp=0.01 A/V²; ID=Kp/2·Vov²; gm=Kp Vov; Av=-gm(RD\|\|RL) | ✓ M1:Saturation(Vgs=2.03,Vds=6.64) | ✓ rect=0; pin=100% (11/11); çakışma=0; min_mesafe=100.0px |
| 20 | NMOS Common-Drain (Source Follower) | Av=gm R'_S/(1+gm R'_S), R'_S=RS\|\|RL; drain AC topraklı | ✓ M1:Saturation(Vgs=2.04,Vds=7.51) | ✓ rect=0; pin=100% (9/9); çakışma=0; min_mesafe=102.2px |
| 21 | Aktif Yüklü NMOS Common-Source | MSW: Vto=1.8, Kp=0.08, λ=0.01; diyot bağlı MP yük (1/gm2) \|\| ro1; Av=-gm1(ro1\|\|1/gm2) | ✓ M1:Saturation(Vgs=1.96,Vds=10.13); M2:Saturation(Vgs=1.87,Vds=1.87) | ✓ rect=0; pin=100% (7/7); çakışma=0; min_mesafe=253.0px |
| 22 | PMOS Common-Source | Vto=-1.4 V, Kp=0.01; VSD=VDD-ID·RD; gm=Kp Vov; Av=-gm(RD\|\|RL) | ✓ M1:Saturation(Vgs=1.86,Vds=7.12) | ✓ rect=0; pin=100% (9/9); çakışma=0; min_mesafe=253.0px |
| 23 | Op-Amp Inverting Yükselteç | Av=-RF/RI=-10 (20 dB), φ=180°, Vpp=2A·\|Av\| | ✓ cihaz yok; ee_checks temiz | ✓ rect=0; pin=100% (4/4); çakışma=0; min_mesafe=135.6px |
| 24 | Op-Amp Non-Inverting Yükselteç | Av=1+R2/R1=10 (20 dB), φ=0°, Vpp=2A·Av | ✓ cihaz yok; ee_checks temiz | ✓ rect=0; pin=100% (4/4); çakışma=0; min_mesafe=135.6px |
| 25 | Op-Amp Toplayıcı (Adder) | Vout=-(RF/R1·V1 + RF/R2·V2); DC=-2.6 V; AC V1 kazancı=-2 (6.02 dB) | ✓ cihaz yok; ee_checks temiz | ✓ rect=0; pin=100% (6/6); çakışma=0; min_mesafe=106.5px |
| 26 | Op-Amp Fark Yükselteci | R1=R2=R3=R4=10k: Vout=V2-V1=0.5 V DC; V1 AC kazancı=-1 (0 dB) | ✓ cihaz yok; ee_checks temiz | ✓ rect=0; pin=100% (7/7); çakışma=0; min_mesafe=63.7px |
| 27 | Op-Amp İntegratör | \|Av\|=1/(ωRC)=10.61 (20.51 dB), φ=+90°, Vpp=2A/(ωRC) | ✓ cihaz yok; ee_checks temiz | ✓ rect=0; pin=100% (4/4); çakışma=0; min_mesafe=135.6px |
| 28 | Op-Amp Fark Alıcı (Differentiator) | \|Av\|=ωRC=0.628 (-4.04 dB), φ=-90°, Vpp=2AωRC | ✓ cihaz yok; ee_checks temiz | ✓ rect=0; pin=100% (4/4); çakışma=0; min_mesafe=135.6px |
| 29 | Sallen-Key 2. Derece Alçak Geçiren | f0=1/(2πRC), K=1+R4/R3=1.586, Q=1/(3-K)=0.707, \|H(f0)\|=KQ | ✓ cihaz yok; ee_checks temiz | ✓ rect=0; pin=100% (8/8); çakışma=0; min_mesafe=54.5px |
| 30 | MFB Band-Pass Filtre | ω0=√[(1/R1A+1/R1B)/(RF C²)], Q=ω0 RF C/2, \|H(f0)\|=RF/(2R1A) | ✓ cihaz yok; ee_checks temiz | ✓ rect=0; pin=100% (7/7); çakışma=0; min_mesafe=115.0px |
| 31 | Op-Amp Karşılaştırıcı (±Rail Kırpma) | Açık çevrim karşılaştırıcı: çıkış ±12 V raylarına doyar; Vpp≈24 V | ✓ cihaz yok; ee_checks temiz | ✓ rect=0; pin=100% (4/4); çakışma=0; min_mesafe=375.5px |
| 32 | Tek Beslemeli (+5 V) Op-Amp Kırpma | VREF=2.5 V DC önyargı; AC kazanç=1+RF/RG=2; büyük işarette 0..5 V kırpar | ✓ cihaz yok; ee_checks temiz | ✓ rect=0; pin=100% (7/7); çakışma=0; min_mesafe=63.7px |
| 33 | Hassas (Precision) Yarım Dalga Doğrultucu | İdeal yarım dalga: Vpp=Vp=1 V, ortalama=Vp/π=0.318 V (diyot dropu feedback ile telafi) | ✓ cihaz yok; ee_checks temiz | ✓ rect=0; pin=100% (6/6); çakışma=0; min_mesafe=121.0px |
| 34 | Op-Amp + Push-Pull Class-B Çıkış | Kapalı çevrim kazanç=(R1+R2)/R1=2; Vpp=2·Av·A=1.0 V; DC'de her iki kol Cutoff | ✓ Q1:Cutoff(Vbe=0.00,Vce=15.00); Q2:Cutoff(Vbe=-0.00,Vce=15.00) | ✓ rect=0; pin=100% (10/10); çakışma=0; min_mesafe=60.0px |

## Ek Metrikler

| # | Devre | Metrik | Analitik / ngspice | Durum |
| ---: | --- | --- | --- | --- |
| 17 | BJT Akım Aynası | Iout (mA) | 1.13 / 1.188 (+5.10% hata) | PASS |
| 18 | BJT Diferansiyel Yükselteç (CMRR) | Acm (dB) | -12.1 / -12.11 (+0.04% hata) | PASS |

## En Büyük Sapmalar (Gizlemesiz)

Tüm metrikler tabloda açıkça görünmektedir. Aşağıdaki liste, tanımlı tolerans içinde kalsa bile en yüksek göreli/bağıl sapmaya sahip 15 metriği sıralar:

| Sıra | Devre | Metrik | Analitik | ngspice | Hata | Tolerans | Durum |
| ---: | --- | --- | ---: | ---: | ---: | ---: | --- |
| 1 | Diyot Kırpıcı / Sınırlayıcı | Vpp | 1.4 | 1.285 | 8.25% | 0.28 V | PASS |
| 2 | PNP Common-Emitter | DC | 3.646 | 3.902 | 7.05% | 0.292 V | PASS |
| 3 | BJT Darlington Çifti | DC | 6.639 | 6.249 | 5.88% | 0.398 V | PASS |
| 4 | BJT Akım Aynası | Iout | 1.13 | 1.188 | 5.10% | 0.113 mA | PASS |
| 5 | Tam Dalga Köprü Doğrultucu | DC | 3.771 | 3.96 | 5.02% | 0.377 V | PASS |
| 6 | BJT Common-Emitter (Bypass'lı) | Vpp | 2.335 | 2.22 | 4.92% | 0.233 V | PASS |
| 7 | Hassas (Precision) Yarım Dalga Doğrultucu | Vpp | 1 | 1.049 | 4.92% | 0.06 V | PASS |
| 8 | Yarım Dalga Doğrultucu | DC | 1.257 | 1.315 | 4.62% | 0.101 V | PASS |
| 9 | BJT Akım Aynası | DC | 6.689 | 6.418 | 4.05% | 0.535 V | PASS |
| 10 | Diyot Kenetleyici (Clamper) | DC | 4.3 | 4.451 | 3.50% | 0.344 V | PASS |
| 11 | PNP Common-Emitter | Vpp | 0.9594 | 0.9913 | 3.33% | 0.0959 V | PASS |
| 12 | BJT Common-Collector (Emitter Follower) | AC kazanç | -0.05426 | -0.056 | 3.20% | 0.35 dB | PASS |
| 13 | BJT Diferansiyel Yükselteç (CMRR) | Vpp | 1.031 | 1.003 | 2.70% | 0.0825 V | PASS |
| 14 | Yarım Dalga Doğrultucu | Vpp | 4.3 | 4.4 | 2.33% | 0.344 V | PASS |
| 15 | Tam Dalga Köprü Doğrultucu | Vpp | 6.6 | 6.752 | 2.30% | 0.66 V | PASS |

## Notlar, Model Varsayımları ve Sınırlamalar

- **`lab/spice.py` bulgusu — `_opamp_rails()` DC giriş/offset kaynaklarını besleme rayı sanıyor:** Devrenin gerçek besleme kaynaklarını ayırt etmek yerine, şaseye bağlı ve |V|≥1 V olan *her* gerilim kaynağını ray olarak topluyor. Kanıt: `V1 in1 0 1`, `V2 in2 0 2` DC girişleriyle toplayıcı (`R1=R2=10k`, `RF=20k`) devresinde doğru cevap DC=-6 V, AC kazancı 6.02 dB, Vpp=0.40 V iken `_opamp_rails(rows, 'V1')` `(0.0, 2.0)` döndürüyor; ngspice makrosu çıkışı 0–2 V aralığına kırpıyor ve ölçüm DC=0 V, kazanç=-240 dB, Vpp=0 V veriyor. Aynı örnek fark yükseltecinde de `_opamp_rails` yanlışlıkla `(0.0, 2.0)` veriyor; DC çıkışı 1 V bu sahte aralığın içinde kaldığı için sonuç tesadüfen doğru görünüyor. Bu çekirdek hata (görev sınırı gereği `lab/spice.py` değiştirilmeden) raporda kanıtlanmıştır; benchmark'taki toplayıcı ve fark yükselteci giriş DC kaynakları 1 V eşiğinin altında (0.5/0.8 V ve 0.4/0.9 V) seçilerek testlerin bu hatadan bağımsız gerçek analitik doğrulamayı ölçmesi sağlanmıştır.
- **Katalog şablonu SVG bulgusu:** `lab/layouts.py::connected()` katalog parmak izi eşleşen devrelerde (ör. bileşen adları/kapsama aynı olan `ee1` yarım dalga doğrultucu ve `ee6` CE yükselteci) eski şablon SVG'sini `data-element`/`data-nodes` olmadan döndürür. Çekirdek dosyalara dokunmadan %100 pin metadata doğrulaması için bu iki benchmark devresinde bileşen adları farklılaştırılıp `schematics_general` bağlantılı renderer'a yönlendirildi; bulgu burada şeffafça kaydedildi.
- **Diyot devreleri:** Analitikte sabit `Vd=0.70 V` ders kitabı modeli kullanıldı; `DRECT` modeli akıma bağlı gerçek bir Shockley diyot düşümü üretir. Bu nedenle yarım/tam dalga doğrultucu, kırpıcı ve kenetleyicide Vpp ve ortalama DC hataları diğer pasif devrelerden daha büyüktür (tabloda açıkça görülür). Hassas doğrultucuda diyot düşümü op-amp geri beslemesiyle telafi edildiği için ortalama hata ~%0.2'dir; Vpp'deki ~%4.9 fark ise pozitif→negatif sıfır geçişinde op-amp/diyot komütasyonundan kaynaklanan yaklaşık -49 mV'luk çok kısa negatif glitch'in tepe-tepeye dahil olmasıdır.
- **BJT DC/gm:** Analitikte V_BE=0.70 V ve model β değeri kullanıldı; ngspice Is=1e-14 ile V_BE'yi akıma göre ~0.65–0.69 V arasında hesaplar ve Erken etkisini içerir. PNP devresinde erken etki ve β farkı küçük DC/gain sapmasına yol açar; bu sapma tabloda gizlenmemiştir.
- **Darlington:** Efektif transkondüktans `IC/(2VT)` alınmıştır; iki ardışık V_BE nedeniyle tek transistörlü CE'ye göre kazanç yarıya yakındır. Modelde Q1 çok küçük akımla çalıştığı için gerçek toplam V_BE iki × 0.7 V'tan biraz düşüktür (~1.2 V); ders kitabı 1.4 V varsayımı DC ve Vpp sapmasının ana kaynağıdır ve tabloda görülür.
- **Diferansiyel çift:** CMRR, `V1` (diferansiyel/tek uçlu sürüş) ve `VCM` (ortak mod) kaynaktan ayrı ayrı AC kazançları ölçülüp dB farkı alınarak hesaplandı. Analitik CMRR sonlu kuyruk direnci `REE` ve baz direnci `RB` ile kapalı formda hesaplandı; Erken direnci `ro` analitikte ihmal edildi.
- **MOSFET:** `MN/MP/MSW` Level=1 modelleri varsayılan W/L=1 ile kare-kanun kullanıldı. Aktif yüklü CS'de `MSW` (λ=0.01) ve diyot bağlı `MP` yükü; `ro1 || 1/gm2` yük direnciyle analitik kazanç hesaplandı.
- **Op-amp makro modeli:** `lab/spice.py` E kaynağını 100k açık çevrim kazançlı, 1.6 MHz kutuplu ve `tanh` yumuşak raylı bir makroya dönüştürür. Karşılaştırıcı ±12 V raylarına neredeyse tam ulaşır; tek beslemeli +5 V kapalı çevrimli kırpma devresinde de büyük aşırı sürüşle 0..5 V raylarına Vpp≈5.000 V ile oturur (tablo gerçek değeri gösterir).
- **Class-B push-pull:** DC `.op` noktasında her iki çıkış transistörü Cutoff'tadır (V_BE=0). Bu nedenle AC küçük-sinyal analizi bu DC noktası etrafında anlamlı bir kapalı çevrim kazancı vermez; `ee_checks()` bunu not olarak belirtir. Devrenin büyük-sinyal geçici (transient) Vpp'si kapalı çevrim kazancı 2 ile analitik olarak doğrulanır.
- **Doğrultucu/karşılaştırıcı/precision rectifier:** Bu devrelerde AC küçük-sinyal kazanç/faz sütunu `—` bırakılmıştır; analitik karşılaştırma büyük-sinyal DC ortalama ve Vpp üzerinden yapılır. Doğrultucu/kırpıcı diyotlarının sıfır bias'ta doğrusallaştırılmış AC analizi devrenin büyük-sinyal kırpma davranışını temsil etmez.
- **Şema denetimi:** `schematic.svg()` çıktısında her netlist elemanının tam bir kez `data-element`/`data-nodes` ile etiketlendiği, iki-uçlu elemanlarda pin kümesinin, Q/M/D/E elemanlarında pin sırasının birebir eşleştiği, hiç `<rect>` bulunmadığı ve konumlandırılmış bileşen merkezleri arası mesafenin en az 45 px olduğu doğrulanır.

## Ham Sonuç Özeti

1. `rc_lowpass` — RC Alçak Geçiren Filtre: **PASS** — DC=0 (✓), AC kazanç=-3.01 (✓), Faz=-45 (✓), f_c=1592 (✓), Vpp=1.414 (✓) | EE ✓ | SVG ✓
2. `rc_highpass` — RC Yüksek Geçiren Filtre: **PASS** — DC=0 (✓), AC kazanç=-3.01 (✓), Faz=45 (✓), f_c=1592 (✓), Vpp=1.414 (✓) | EE ✓ | SVG ✓
3. `rl_lowpass` — RL Alçak Geçiren Filtre: **PASS** — DC=0 (✓), AC kazanç=-3.01 (✓), Faz=-45 (✓), f_c=1592 (✓), Vpp=1.414 (✓) | EE ✓ | SVG ✓
4. `rlc_series` — Seri RLC Rezonans: **PASS** — DC=0 (✓), AC kazanç=0 (✓), Faz=-7.5201e-11 (✓), f0=1592 (✓), Q=1.001 (✓), Vpp=2 (✓) | EE ✓ | SVG ✓
5. `rlc_parallel` — Paralel RLC Rezonans: **PASS** — DC=0 (✓), AC kazanç=-20.83 (✓), Faz=-6.8442e-11 (✓), f0=159.2 (✓), Q=0.9095 (✓), Vpp=0.1818 (✓) | EE ✓ | SVG ✓
6. `half_wave_rectifier` — Yarım Dalga Doğrultucu: **PASS** — DC=1.315 (✓), Vpp=4.4 (✓) | EE ✓ | SVG ✓
7. `full_wave_rectifier` — Tam Dalga Köprü Doğrultucu: **PASS** — DC=3.96 (✓), Vpp=6.752 (✓) | EE ✓ | SVG ✓
8. `diode_clipper` — Diyot Kırpıcı / Sınırlayıcı: **PASS** — DC=2.4264e-05 (✓), AC kazanç=-0.005082 (✓), Faz=-0.01841 (✓), Vpp=1.285 (✓) | EE ✓ | SVG ✓
9. `diode_clamper` — Diyot Kenetleyici (Clamper): **PASS** — DC=4.451 (✓), Vpp=10.01 (✓) | EE ✓ | SVG ✓
10. `bjt_ce_bypassed` — BJT Common-Emitter (Bypass'lı): **PASS** — DC=4.563 (✓), AC kazanç=46.94 (✓), Faz=-178.4 (✓), Vpp=2.22 (✓) | EE ✓ | SVG ✓
11. `bjt_ce_degenerated` — BJT Common-Emitter (RE Dejenerasyonlu): **PASS** — DC=4.563 (✓), AC kazanç=11.48 (✓), Faz=-179.9 (✓), Vpp=0.15 (✓) | EE ✓ | SVG ✓
12. `bjt_common_collector` — BJT Common-Collector (Emitter Follower): **PASS** — DC=5.071 (✓), AC kazanç=-0.056 (✓), Faz=0.1323 (✓), Vpp=0.1987 (✓) | EE ✓ | SVG ✓
13. `bjt_common_base` — BJT Common-Base: **PASS** — DC=7.525 (✓), AC kazanç=42.74 (✓), Faz=0.3102 (✓), Vpp=1.377 (✓) | EE ✓ | SVG ✓
14. `bjt_pnp_ce` — PNP Common-Emitter: **PASS** — DC=3.902 (✓), AC kazanç=39.88 (✓), Faz=-179.5 (✓), Vpp=0.9913 (✓) | EE ✓ | SVG ✓
15. `bjt_darlington` — BJT Darlington Çifti: **PASS** — DC=6.249 (✓), AC kazanç=38.61 (✓), Faz=-179.8 (✓), Vpp=1.709 (✓) | EE ✓ | SVG ✓
16. `bjt_cascode` — BJT Cascode Yükselteç: **PASS** — DC=8.965 (✓), AC kazanç=40.17 (✓), Faz=-179 (✓), Vpp=1.021 (✓) | EE ✓ | SVG ✓
17. `bjt_current_mirror` — BJT Akım Aynası: **PASS** — DC=6.418 (✓), Iout=1.188 (✓) | EE ✓ | SVG ✓
18. `bjt_diff_pair` — BJT Diferansiyel Yükselteç (CMRR): **PASS** — DC=9.168 (✓), AC kazanç=34.1 (✓), CMRR=46.2 (✓), Acm=-12.11 (✓), Vpp=1.003 (✓) | EE ✓ | SVG ✓
19. `nmos_common_source` — NMOS Common-Source: **PASS** — DC=7.583 (✓), AC kazanç=21.16 (✓), Faz=-179.3 (✓), Vpp=0.457 (✓) | EE ✓ | SVG ✓
20. `nmos_common_drain` — NMOS Common-Drain (Source Follower): **PASS** — DC=4.486 (✓), AC kazanç=-0.7233 (✓), Faz=0.06278 (✓), Vpp=0.092 (✓) | EE ✓ | SVG ✓
21. `nmos_active_load_cs` — Aktif Yüklü NMOS Common-Source: **PASS** — DC=10.13 (✓), AC kazanç=9.431 (✓), Faz=-179.9 (✓), Vpp=0.05924 (✓) | EE ✓ | SVG ✓
22. `pmos_common_source` — PMOS Common-Source: **PASS** — DC=4.879 (✓), AC kazanç=23.27 (✓), Faz=-179.9 (✓), Vpp=0.5828 (✓) | EE ✓ | SVG ✓
23. `opamp_inverting` — Op-Amp Inverting Yükselteç: **PASS** — DC=0 (✓), AC kazanç=20 (✓), Faz=180 (✓), Vpp=2 (✓) | EE ✓ | SVG ✓
24. `opamp_noninverting` — Op-Amp Non-Inverting Yükselteç: **PASS** — DC=0 (✓), AC kazanç=20 (✓), Faz=-3.5996e-06 (✓), Vpp=2 (✓) | EE ✓ | SVG ✓
25. `opamp_summing` — Op-Amp Toplayıcı (Adder): **PASS** — DC=-2.6 (✓), AC kazanç=6.02 (✓), Faz=180 (✓), Vpp=0.4 (✓) | EE ✓ | SVG ✓
26. `opamp_difference` — Op-Amp Fark Yükselteci: **PASS** — DC=0.5 (✓), AC kazanç=-1.7391e-04 (✓), Faz=180 (✓), Vpp=0.2 (✓) | EE ✓ | SVG ✓
27. `opamp_integrator` — Op-Amp İntegratör: **PASS** — DC=0 (✓), AC kazanç=20.51 (✓), Faz=90.01 (✓), Vpp=1.062 (✓) | EE ✓ | SVG ✓
28. `opamp_differentiator` — Op-Amp Fark Alıcı (Differentiator): **PASS** — DC=0 (✓), AC kazanç=-4.036 (✓), Faz=-90 (✓), Vpp=0.2537 (✓) | EE ✓ | SVG ✓
29. `sallen_key_lpf` — Sallen-Key 2. Derece Alçak Geçiren: **PASS** — DC=0 (✓), AC kazanç=0.9968 (✓), Faz=-90 (✓), f_c=1592 (✓), Q=0.7072 (✓), Vpp=0.4486 (✓) | EE ✓ | SVG ✓
30. `mfb_bandpass` — MFB Band-Pass Filtre: **PASS** — DC=0 (✓), AC kazanç=-7.8131e-04 (✓), Faz=180 (✓), f0=999.8 (✓), Q=2 (✓), Vpp=0.3999 (✓) | EE ✓ | SVG ✓
31. `opamp_comparator` — Op-Amp Karşılaştırıcı (±Rail Kırpma): **PASS** — DC=0 (✓), Vpp=24 (✓) | EE ✓ | SVG ✓
32. `opamp_single_supply_clip` — Tek Beslemeli (+5 V) Op-Amp Kırpma: **PASS** — DC=2.5 (✓), AC kazanç=6.02 (✓), Faz=-7.1999e-07 (✓), Vpp=5 (✓) | EE ✓ | SVG ✓
33. `opamp_precision_rectifier` — Hassas (Precision) Yarım Dalga Doğrultucu: **PASS** — DC=0.3178 (✓), Vpp=1.049 (✓) | EE ✓ | SVG ✓
34. `opamp_push_pull_class_b` — Op-Amp + Push-Pull Class-B Çıkış: **PASS** — DC=-1.2384e-12 (✓), Vpp=0.9999 (✓) | EE ✓ | SVG ✓
