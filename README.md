# 🖼️ Pro Görsel Format Dönüştürücü (Image Format Converter)

Görsellerinizi internete yüklemeden, gizliliğinizi koruyarak ve çoklu iş parçacığı (multi-threading) hızıyla toplu olarak dönüştürüp optimize edebileceğiniz modern, masaüstü tabanlı Python uygulaması.

![Python](https://img.shields.io/badge/Python-3.10+-3776AB?style=flat&logo=python&logoColor=white)
![UI](https://img.shields.io/badge/UI-CustomTkinter-1F6AA5?style=flat)
![Engine](https://img.shields.io/badge/Engine-Pillow-FFD43B?style=flat)
![License](https://img.shields.io/badge/License-MIT-green?style=flat)

---

## 🎯 Projenin Amacı

* **Toplu ve Hızlı İşlem:** Tek tek online sitelerle uğraşmak yerine yüzlerce görseli tek seferde kuyruğa ekleyip işlemci çekirdeklerini kullanarak (paralel işleme) arayüzü dondurmadan saniyeler içinde dönüştürmek.
* **Format Uyumluluğu:** Farklı görsel formatları arasında köprü kurmak ve şeffaf görselleri (`RGBA`) `JPG`/`BMP` formatına çevirirken arka plan rengini kontrol etmek.
* **Boyut ve Kalite Optimizasyonu:** Kalite/sıkıştırma ayarı ve en-boy oranını koruyarak yeniden boyutlandırma (`Lanczos`) ile dosya boyutunu küçültüp ne kadar alan kazanıldığını anlık görmek.
* **Gizlilik ve Düzen:** Tüm işlemler tamamen yerel olarak kendi bilgisayarınızda gerçekleşir; `EXIF`/konum verilerini temizleyebilir veya koruyabilir, klasör yapısını bozmadan çıktı alabilirsiniz.

---

## ✨ Öne Çıkan Özellikler

* **Geniş Format Desteği:** `WEBP`, `JPG/JPEG`, `PNG`, `BMP`, `TIFF`, `ICO` (opsiyonel eklentiyle `HEIC`/`HEIF` ve `AVIF` desteği).
* **Yüksek Hızlı Paralel İşleme:** `ThreadPoolExecutor` ve işlemci çekirdeğine göre dinamik worker yönetimi (`min(8, max(2, os.cpu_count() or 4))`).
* **Yüksek Performanslı Kuyruk (Sayfalama):** Yüzlerce/binlerce dosya eklendiğinde bile kasmayan, sayfa başına 40 öğe gösteren kart tabanlı liste.
* **Canlı Önizleme ve Bilgi Kartı:** Seçili görselin küçük önizlemesi (thumbnail), çözünürlüğü, renk modu (`RGBA`, `RGB` vb.) ve dönüşüm sonrası **boyut kazancı (%)**.
* **Akıllı Şeffaflık & EXIF Yönetimi:**
  * `ImageOps.exif_transpose` ile yan/ters çekilmiş fotoğrafları otomatik hizalama.
  * Şeffaf görseller (`RGBA`/`LA`/`P`) `JPG` veya `BMP`'ye çevrilirken seçilebilir arka plan rengi ile `alpha_composite`.
  * Gizlilik için `EXIF` / `ICC` metadata temizleme veya koruma seçeneği.
* **Dinamik Ayar Paneli:** Seçilen hedef formata göre yalnızca anlamlı ayarlar aktifleşir (`JPG`/`BMP` dışındayken dolgu rengi pasifleşir, `TIFF` için kalite slider'ı devre dışı kalır, `PNG` için etiket *Sıkıştırma Seviyesi* olur).
* **Kalıcı Ayar Hafızası:** Son seçilen format, kalite, tema (`Koyu/Açık`), çıktı klasörü ve tüm tercihler otomatik olarak kaydedilir.
* **İptal ve Güvenli Kapanış:** `threading.Event` ile işlem ortasında güvenli durdurma ve pencere kapatılırken otomatik ayar kaydı.
* **Klasör Yapısını Koruma & Çakışma Kontrolü:** Alt klasör hiyerarşisini çıktı klasörüne yansıtma, sonek (`_converted`) ekleme veya üzerine yazma seçenekleri.
* **Tek Tıkla Çıktı Klasörünü Açma:** Üst araç çubuğundaki **Çıktıyı Aç** butonuyla doğrudan dosya gezginine erişim.

---

## 🛠️ Kurulum

Repoyu bilgisayarınıza indirin veya `app.py` dosyasını bir klasöre kaydedin:

```bash
git clone [https://github.com/Tahayasin37/](https://github.com/Tahayasin37/)<repo-adi>.git
cd <repo-adi>
