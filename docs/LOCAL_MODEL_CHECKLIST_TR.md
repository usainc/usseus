# UsSeus Yerel Model Yapılandırma Kontrol Listesi

Bu kontrol listesi, UsSeus'a LM Studio, Ollama veya uzak bir OpenAI-compatible provider bağlamadan önce uygulanmalıdır. Örnek URL'ler placeholder niteliğindedir; gerçek credential içermez.

## Test Öncesi Güvenlik Sınırları

- [ ] Uygulama yalnızca `127.0.0.1` üzerinde çalışıyor.
- [ ] `AUTH_ENABLED=true`.
- [ ] `LOCALHOST_BYPASS=false`.
- [ ] `SHELL_ENABLED=false`.
- [ ] Shell toggle kapalı ve Shell model testi sırasında açılmayacak.
- [ ] Workspace olarak yalnızca dummy klasör seçildi.
- [ ] API key veya token repoya, README'ye ya da loglara yazılmadı.
- [ ] MCP, email ve calendar entegrasyonları kapalı veya yapılandırılmamış.

Önerilen Windows dummy workspace:

```text
F:\LocalOdysseusTestWorkspace
```

Önerilen macOS dummy workspace:

```text
/Users/<name>/LocalOdysseusTestWorkspace
```

## LM Studio

- [ ] LM Studio çalışıyor.
- [ ] Kullanılacak model indirildi ve yüklendi.
- [ ] OpenAI-compatible local server açık.
- [ ] Server yalnızca ihtiyaç duyulan ağ arayüzünde dinliyor.
- [ ] UsSeus endpoint alanında aşağıdaki local placeholder kullanıldı:

```text
http://127.0.0.1:1234/v1
```

- [ ] UI model listesinde yüklenen model görünüyor.

## Ollama

- [ ] Ollama servisi çalışıyor.
- [ ] Kullanılacak model daha önce pull edildi.
- [ ] Model `ollama list` çıktısında mevcut.
- [ ] UsSeus endpoint alanında aşağıdaki local placeholder kullanıldı:

```text
http://127.0.0.1:11434
```

- [ ] Endpoint yalnızca yerel makineden erişilebilir durumda.

## Uzak Provider

- [ ] Provider URL'si resmi dokümantasyondan doğrulandı.
- [ ] API key yalnızca local environment veya uygulamanın güvenli credential alanında tutuluyor.
- [ ] API key kaynak koda, Git geçmişine, ekran görüntüsüne veya dokümana yazılmadı.
- [ ] Key için mümkün olan en düşük yetki ve kullanım limiti seçildi.
- [ ] Provider'ın veri saklama ve gizlilik politikası değerlendirildi.

## Önerilen Test Sırası

1. UsSeus UI'ını loopback adresinde açın.
2. Endpoint ve provider ayarını ekleyin.
3. Kullanılacak modeli seçin.
4. Tüm tool toggle'ları kapalıyken basit bir sohbet mesajı deneyin.
5. Shell'in kapalı kaldığını doğrulayın.
6. Gerekliyse yalnızca Web veya RAG aracını ayrı ayrı açın.
7. Her araç değişikliğinden sonra Network ve browser console durumunu kontrol edin.
8. Test sonunda gerçek credential veya hassas verinin loglara düşmediğini doğrulayın.

## Başarılı Test Kriterleri

- [ ] Model basit sohbet mesajına yanıt veriyor.
- [ ] Provider/model seçimi sayfa yenilemesinden sonra beklenen şekilde görünüyor.
- [ ] Shell kapalı ve `/api/shell/exec` ile `/api/shell/stream` çağrıları yok.
- [ ] Dummy workspace dışında dosya erişimi denenmedi.
- [ ] Browser console'da yeni kritik hata yok.
- [ ] `data/`, `logs/` ve local env dosyaları Git'e girmiyor.
