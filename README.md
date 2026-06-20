<p align="center">
  <img src="static/assets/brand/usseus-mark.svg" alt="UsSeus" width="96">
</p>

<h1 align="center">UsSeus</h1>

<p align="center">
  A local-first AI workspace for chat, agents, research, documents, notes, tasks, calendar, and local model workflows.
</p>

<p align="center">
  <a href="#quick-start">Quick Start</a> ·
  <a href="docs/setup.md">Setup Guide</a> ·
  <a href="#license-and-attribution">License & Attribution</a> ·
  <a href="CONTRIBUTING.md">Contributing</a> ·
  <a href="ROADMAP.md">Roadmap</a>
</p>

---

## Public repo / local kullanım notu

Bu repository kaynak görünürlüğü için public olabilir; ancak UsSeus public
hosted/static website olarak yayınlanan bir ürün değildir. Uygulama local-first,
backend'li bir AI workspace'tir ve private/self-hosted kullanım için
tasarlanmıştır. Önerilen güvenli başlangıç `127.0.0.1:7000` loopback adresidir.

Shell backend varsayılan olarak kapalı tutulur: `SHELL_ENABLED=false`. Shell
gerçek işletim sistemi komutları çalıştırabilir; workspace bir OS sandbox
değildir. `.env`, API key, token, local DB, log, model dosyaları ve kullanıcı
verileri commit edilmemelidir.

UsSeus, Odysseus tabanlı değiştirilmiş bir local-first fork'tur. Upstream
license ve attribution korunur; public GitHub repository, public hosted
deployment anlamına gelmez.

İlk açılışta `data/auth.json` içinde kullanıcı yoksa login ekranı
`UsSeus İlk Kurulum` modunu gösterir ve ilk admin hesabı burada oluşturulur.
Admin oluşturulduktan sonra ilk kurulum endpoint'i kapanır; public kayıt kapalı
kalır. Default parola yoktur ve parola kaybedilirse local recovery ayrıca
planlanmalıdır.

## Quick Start

> `dev` is the active UsSeus branch. Upstream Odysseus history and attribution
> are preserved.

```bash
git clone https://github.com/usainc/usseus.git
cd usseus
cp .env.example .env
docker compose up -d --build
```

Open `http://localhost:7000` when the containers are healthy. The first admin password is printed in `docker compose logs odysseus`.

Native installs, GPU notes, Windows/macOS instructions, HTTPS, and configuration live in the [setup guide](docs/setup.md).

## UsSeus Local-Safe Setup

This branch carries the private/local UsSeus branding and Turkish UI layer on top
of the upstream Odysseus project. For the first local run, keep the app bound to
loopback, keep auth enabled, and keep host shell execution disabled:

```dotenv
APP_BIND=127.0.0.1
APP_PORT=7000
AUTH_ENABLED=true
LOCALHOST_BYPASS=false
SHELL_ENABLED=false
ODYSSEUS_DISABLE_MCP=1
```

On Windows, use a dummy workspace such as:

```text
F:\LocalOdysseusTestWorkspace
```

Do not use the repo root, a home directory, a real project folder, or any folder
containing credentials as the first workspace. Shell access runs real operating
system commands; the workspace is the working directory, not an OS sandbox.

Before connecting LM Studio, Ollama, or any OpenAI-compatible provider, follow
the Turkish checklist: [docs/LOCAL_MODEL_CHECKLIST_TR.md](docs/LOCAL_MODEL_CHECKLIST_TR.md).

## Kodlama Modu

Kodlama Modu, UsSeus'un seçili workspace içinde dosya okuma/yazma ve gerektiğinde
Shell aracı kullanma iznini session bazlı açar. Varsayılan olarak kapalıdır.
Server tarafında Shell hâlâ ayrıca kapalı başlar; Kodlama Modu için local env'de
`SHELL_ENABLED=true` ile başlatmak ve UI'da "Shell izni ver" onayını vermek
gerekir.

İzin sayfa oturumuna bağlıdır; yenileme veya kapatma sonrası tekrar kapalı kabul
edilir. Workspace dışına path traversal, absolute path escape veya symlink escape
engellenir. `.env`, API key/token/secret dosyaları, local DB, log, `.git/`,
`data/`, `logs/`, `node_modules/` ve benzeri hassas yollar okunmaz/yazılmaz.
Dosya yazma akışı önce diff preview gösterir, ardından kullanıcı "Kaydet" ile
onaylarsa yazar. Public deploy için önerilmez; local/private kullanım içindir.

## Features

- **Chat + Agents** — local/API models, tools, MCP, files, shell, skills, and memory.
- **Cookbook** — hardware-aware model recommendations, downloads, and serving.
- **Deep Research** — multi-step web research with source reading and report generation.
- **Compare** — blind side-by-side model testing and synthesis.
- **Documents** — writing-first editor with AI edits, suggestions, Markdown, HTML, CSV, and syntax highlighting.
- **Email** — IMAP/SMTP inbox with triage, tags, summaries, reminders, and reply drafts.
- **Notes, Tasks + Calendar** — reminders, todos, scheduled agent tasks, and CalDAV sync.
- **Extras** — gallery/image editor, themes, uploads, web search, presets, sessions, and 2FA.

## Demo

A full hover-to-play tour lives on the landing page: [`docs/index.html`](docs/index.html).

## Contributing

Help is welcome. The best entry points are fresh-install testing, provider setup bugs, mobile/editor polish, docs, and small focused refactors. See [CONTRIBUTING.md](CONTRIBUTING.md) and [ROADMAP.md](ROADMAP.md).

## Security

Odysseus is a self-hosted workspace with powerful local tools. Keep auth enabled, keep private data out of Git, and do not expose raw model/service ports publicly. Deployment details are in the [setup guide](docs/setup.md#security-notes).

## Star History

<a href="https://www.star-history.com/?repos=pewdiepie-archdaemon%2Fodysseus&type=date&legend=top-left">
 <picture>
   <source media="(prefers-color-scheme: dark)" srcset="https://api.star-history.com/chart?repos=pewdiepie-archdaemon/odysseus&type=date&theme=dark&legend=top-left" />
   <source media="(prefers-color-scheme: light)" srcset="https://api.star-history.com/chart?repos=pewdiepie-archdaemon/odysseus&type=date&legend=top-left" />
   <img alt="Star History Chart" src="https://api.star-history.com/chart?repos=pewdiepie-archdaemon/odysseus&type=date&legend=top-left" />
 </picture>
</a>

## License and Attribution

AGPL-3.0-or-later -- see [LICENSE](LICENSE) and [ACKNOWLEDGMENTS.md](ACKNOWLEDGMENTS.md).

UsSeus is a modified fork based on Odysseus. The upstream Odysseus license,
copyright notices, and third-party attribution are preserved.
