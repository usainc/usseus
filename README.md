<p align="center">
  <img src="static/assets/brand/usseus-mark.svg" alt="UsSeus" width="96">
</p>

<h1 align="center">UsSeus</h1>

<p align="center">
  Local-first AI coding workspace, powered by local or API models, with guarded file editing and optional Shell permission.
</p>

<p align="center">
  <a href="#hizli-kurulum">Hızlı Kurulum</a> ·
  <a href="#macos-kurulum">macOS</a> ·
  <a href="#windows-kurulum">Windows</a> ·
  <a href="#guvenli-varsayilanlar">Güvenli Varsayılanlar</a> ·
  <a href="#lisans-ve-attribution">Lisans</a>
</p>

---

## Proje Notu

UsSeus, Odysseus tabanlı geliştirilmiş local-first bir AI coding workspace'tir.
Yerel veya API modelleriyle çalışır, seçili workspace dosyalarını diff/preview
onayıyla düzenler ve Kodlama Modu üzerinden güvenli agentic geliştirme akışları
sunar.

UsSeus App public GitHub repository olarak paylaşılabilir, ancak public
hosted/static website değildir. Uygulama local-first backend ile çalışan,
private/self-hosted kullanım için hazırlanmıştır.

Varsayılan güvenli çalışma modeli:

- Uygulama loopback üzerinde çalışır: `127.0.0.1`
- Auth açık kalır: `AUTH_ENABLED=true`
- Localhost bypass kapalı kalır: `LOCALHOST_BYPASS=false`
- Shell backend kapalı başlar: `SHELL_ENABLED=false`
- API key, token, `.env`, local DB, `data/`, `logs/` ve kullanıcı dosyaları repo'ya konmaz.

Shell gerçek işletim sistemi komutları çalıştırabilir. Workspace yalnızca çalışma
dizini sınırıdır; işletim sistemi seviyesinde sandbox değildir. Bu yüzden Shell
kapalı başlar ve yalnızca açık kullanıcı/session izniyle kullanılmalıdır.

## Hızlı Kurulum

```bash
git clone https://github.com/usainc/usseus.git
cd usseus
cp .env.example .env
```

`.env` içinde güvenli başlangıç değerleri:

```dotenv
APP_BIND=127.0.0.1
APP_PORT=7000
AUTH_ENABLED=true
LOCALHOST_BYPASS=false
SHELL_ENABLED=false
ODYSSEUS_DISABLE_MCP=1
```

İlk açılışta admin hesabı kurulum ekranından oluşturulur. Default parola yoktur.
Parolanı güvenli sakla; parolayı repo'ya, `.env` içine veya loglara yazma.

## macOS Kurulum

macOS için önerilen yol native çalıştırmadır. Özellikle Apple Silicon
cihazlarda Docker, Metal GPU'ya doğrudan erişemediği için yerel model tarafında
native kullanım daha uygundur.

```bash
git clone https://github.com/usainc/usseus.git
cd usseus
cp .env.example .env
chmod +x start-macos.sh
./start-macos.sh
```

Varsayılan adres:

```text
http://127.0.0.1:7860
```

Notlar:

- `start-macos.sh` Homebrew bağımlılıklarını kontrol eder, `venv` oluşturur,
  Python paketlerini kurar ve uygulamayı başlatır.
- Homebrew yoksa önce kur:

```bash
/bin/bash -c "$(curl -fsSL https://raw.githubusercontent.com/Homebrew/install/HEAD/install.sh)"
```

- macOS dosya çalıştırmayı engellerse:

```bash
xattr -dr com.apple.quarantine .
```

- Port çakışırsa:

```bash
ODYSSEUS_PORT=7900 ./start-macos.sh
```

## Windows Kurulum

PowerShell ile:

```powershell
git clone https://github.com/usainc/usseus.git
cd usseus
copy .env.example .env
py -3.11 -m venv venv
venv\Scripts\Activate.ps1
pip install -r requirements.txt
python setup.py
python -m uvicorn app:app --host 127.0.0.1 --port 7000
```

Adres:

```text
http://127.0.0.1:7000
```

## Docker Kurulum

Docker, hızlı local deneme için kullanılabilir:

```bash
git clone https://github.com/usainc/usseus.git
cd usseus
cp .env.example .env
docker compose up -d --build
```

Adres:

```text
http://127.0.0.1:7000
```

Docker Compose web UI portunu varsayılan olarak loopback'e bind eder. LAN veya
public erişim isteniyorsa önce auth, cookie, reverse proxy ve ağ güvenliği ayrıca
değerlendirilmelidir.

## Güvenli Varsayılanlar

İlk test için önerilen `.env`:

```dotenv
APP_BIND=127.0.0.1
APP_PORT=7000
AUTH_ENABLED=true
LOCALHOST_BYPASS=false
SECURE_COOKIES=false
SHELL_ENABLED=false
ODYSSEUS_DISABLE_MCP=1
ODYSSEUS_INPROCESS_POLLERS=0
ODYSSEUS_INPROCESS_TASKS=0
```

İlk workspace olarak gerçek proje klasörü, home dizini veya disk kökü kullanma.
Güvenli test için ayrı dummy klasör kullan:

```text
F:\LocalOdysseusTestWorkspace
```

macOS/Linux için örnek:

```text
~/UsSeusTestWorkspace
```

## Yerel Model Bağlama

LM Studio:

```text
http://127.0.0.1:1234/v1
```

Ollama:

```text
http://127.0.0.1:11434
```

Önerilen test sırası:

1. UsSeus'u local aç.
2. Settings içinden endpoint/provider ekle.
3. Model listesinin geldiğini doğrula.
4. Basit bir mesaj dene.
5. Web/RAG araçlarını ihtiyaç olursa sonra aç.
6. Shell kapalı kalsın.

Yerel model takılması, boş yanıt veya uzun bekleme yaşarsan:

- Daha küçük/kararlı model dene.
- Context/input token bütçesini düşür.
- Yanıt timeout değerini artır.
- Agent modunda gereksiz araçları kapat.

## UsSeus Coding Mode

UsSeus Coding Mode, seçili workspace içinde dosya okuma/yazma, değişiklikleri
diff/preview ile inceleme ve gerektiğinde açık Shell izni verme için
tasarlanmıştır. Amaç, local makinede agentic coding workflow çalıştırırken
kullanıcının dosya değişikliklerini görüp onaylayabilmesidir.

Varsayılan durum:

- Server tarafında Shell kapalıdır: `SHELL_ENABLED=false`
- UI'da "Shell izni ver" onayı olmadan Shell kullanılmaz.
- İzin session bazlıdır; sayfa yenilenince tekrar kapalı başlar.
- Dosya yazma akışı diff/preview gösterir; değişiklikler review edilmelidir.
- Workspace dışı path traversal, absolute path escape ve hassas dosyalar engellenir.

Kodlama Modu test edilirken yalnızca dummy workspace kullan:

```text
F:\LocalOdysseusTestWorkspace
```

Shell'i sadece bilinçli local test için aç:

```bash
SHELL_ENABLED=true ./start-macos.sh
```

Windows native örnek:

```powershell
$env:SHELL_ENABLED="true"
python -m uvicorn app:app --host 127.0.0.1 --port 7000
```

## Özellikler

- Sohbet ve agent akışları
- UsSeus App ve local-first workflow
- UsSeus Local Model Workspace ile yerel/API model endpointleri
- Türkçe UI ve UsSeus branding
- Model picker ve provider ayarları
- Web/RAG toggles
- Doküman, not, görev, takvim ve hafıza panelleri
- UsSeus Coding Mode, diff/preview onaylı dosya düzenleme ve opsiyonel Shell izni
- macOS/Windows native launcher ve portable packaging yönü
- Favicon/PWA ikonları ve UsSeus marka görselleri

## Sorun Giderme

Port doluysa:

```bash
APP_PORT=7001 ./start-macos.sh
```

Python sürümü eskiyse Python 3.11+ kullan.

macOS Apple Silicon için Homebrew Python tercih edilir:

```bash
brew install python@3.11
```

Login ekranında "Invalid credentials" görürsen doğru kullanıcıyı ve ilk kurulumda
oluşturduğun admin parolasını kullan. Default admin parolası yoktur.

## Güvenlik

- Public internete doğrudan açma.
- `APP_BIND=0.0.0.0` kullanmadan önce reverse proxy, HTTPS ve auth politikasını
  ayrıca planla.
- `LOCALHOST_BYPASS=false` bırak.
- `SHELL_ENABLED=false` varsayılanını koru.
- Gerçek API key/token/secret değerlerini commit etme.
- `.env`, `data/`, `logs/`, `branding-source/` repo'ya girmemeli.

## Lisans ve Attribution

AGPL-3.0-or-later lisansı korunur. Ayrıntılar için [LICENSE](LICENSE) ve
[ACKNOWLEDGMENTS.md](ACKNOWLEDGMENTS.md) dosyalarına bak.

UsSeus, Odysseus tabanlı değiştirilmiş bir fork'tur. Upstream lisans,
copyright ve üçüncü taraf attribution notları korunur.
