# antigravity-ss-cleaner

Antigravity oturumlarında yapay zekâya gönderdiğiniz ekran görüntülerini (SS), ajan işini bitirdiğinde **yalnızca gönderilen dosyaları tespit ederek otomatik olarak Çöp Kutusuna (`gio trash`) taşıyan** global lifecycle hook eklentisi.

> **Sohbet hafızası korunur:** Eklenti yalnızca bilgisayarınızdaki orijinal ekran görüntüsünü (ör. `~/Pictures/Screenshots` veya `~/Desktop`) Çöp Kutusuna taşır. Antigravity'nin sohbet geçmişindeki dahili kopyasına **asla dokunmaz**; bu sayede aynı sohbette görselle ilgili sonradan soru sormaya devam edebilirsiniz.

---

## Nasıl Çalışır?

1. Antigravity her yanıt/işlem turunu tamamladığında yerleşik **`Stop` lifecycle hook** (`~/.gemini/config/hooks.json`) otomatik olarak `src/hook_runner.py` dosyasını çalıştırır.
2. Script, `stdin` üzerinden gelen `transcriptPath` dosyasındaki `USER_INPUT` adımlarından **yalnızca sizin gönderdiğiniz görselleri** okur.
3. **Hibrit Akıllı Eşleştirme (Mod 1):**
   - **Aşama 1 (Birebir SHA-256):** Dosya boyutu ve SHA-256 özeti birebir aynıysa anında eşleştirir.
   - **Aşama 2 (En-Boy Oranı + 256-bit Algısal dHash):** Antigravity yüklenen büyük ekran görüntülerini (ör. `1920x1200` -> `1024x640`) otomatik ölçeklendirdiği için, önce yalnızca görsel başlığından en-boy oranını filtreler, ardından Pillow ile 256-bit `dHash` Hamming mesafesi (`<= 12`) üzerinden orijinal ekran görüntüsünü kesin olarak tespit eder.
4. **Güvenli Çöp Kutusu (`gio trash`):** Eşleşen dosyayı kalıcı olarak silmek yerine sistemin Çöp Kutusuna taşır (`gio trash` -> `trash-put` -> Freedesktop Trash yedek zinciri).
5. **Tekrarsız Çalışma:** İşlenen görseller `~/.cache/antigravity-ss-cleaner/processed_media.json` içinde saklanır; aynı görsel sonraki turlarda tekrar taranmaz.

---

## Kurulum (Global)

```bash
git clone https://github.com/hunte-av/antigravity-ss-cleaner.git
cd antigravity-ss-cleaner
chmod +x install.sh uninstall.sh
./install.sh
```

Kurulum scripti:
- `~/.gemini/config/hooks.json` içine `antigravity-ss-cleaner` global `Stop` kancasını diğer kancalarınıza dokunmadan ekler.
- `~/.config/antigravity-ss-cleaner/config.json` yapılandırma dosyasını oluşturur.

## Kaldırma

```bash
./uninstall.sh
```

---

## Yapılandırma

`~/.config/antigravity-ss-cleaner/config.json`:

```json
{
  "watch_dirs": [
    "~/Pictures/Screenshots",
    "~/Desktop"
  ],
  "recursive": false,
  "delete_mode": "trash",
  "dhash_size": 16,
  "dhash_max_distance": 12,
  "aspect_ratio_tolerance": 0.03,
  "supported_extensions": [".png", ".jpg", ".jpeg", ".webp", ".bmp"],
  "enabled": true
}
```

- `watch_dirs`: Taranacak ekran görüntüsü klasörleri (symlink ve klasör dışı yollar güvenlik nedeniyle reddedilir).
- `delete_mode`: `"trash"` (önerilen, Çöp Kutusu) veya `"permanent"` (kalıcı silme).
- `enabled`: Kancayı geçici olarak kapatmak için `false` yapabilirsiniz.

## Loglar & Testler

- İşlem logları: `~/.cache/antigravity-ss-cleaner/cleaner.log`
- Testleri çalıştırmak için:

```bash
python3 -m unittest discover -s tests -v
```
