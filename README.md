# Reactor AI Router

Choose a model in Pi or send requests to one local API. Reactor adds a settings panel to **Omarchy Agents** with live memory usage, model filters and editable AUTO routing rules. It runs as a user service and adds no tray icon. English and Russian UI.

![Reactor in Omarchy with GPU, iGPU, CPU and model selection](preview.png)

[See the AUTO settings](docs/auto.png) · [Русское руководство](#руководство-на-русском) · [MIT license](LICENSE)

Both screenshots show the QML interface with sample devices and models. No model weights, accounts or inference engines are bundled.

## Requirements

- Omarchy Quattro with Quickshell and user systemd. The built-in Agents panel must already be installed. If its files are missing, the Reactor installer stops before making any changes. A different panel revision or local edits can also block setup.
- Python 3.11+ with venv and pip, Git, Pi (`pi` on PATH), and the standard Omarchy utilities including `jq` and `wl-copy`. [Python packages](requirements.txt) are installed in a separate environment.
- For commands copied from **cURL**, use curl 7.76.0+ for local GET, 7.82.0+ for local POST (`--json`) and **8.3.0+ for VPN or HTTPS** (`--variable`, `--expand-header`). Network setup requires Linux, systemd, Polkit and `ip` (iproute2) for VPN discovery.
- For local text inference, install a compatible model with Omarchy Local AI or use native mode with your own `llama-server` and `llama-swap`. Empty installations can open settings but cannot generate text with AUTO until a compatible local profile participates.
- Optional services include supported Omarchy Agents providers, TypeSafe JEV for routing and Hugging Face for discovery and downloads. Native image and video models need compatible weights, stable-diffusion.cpp for images, or PyTorch, [Diffusers dependencies](requirements-video.txt) and FFmpeg with libx264 for video. Third-party software and weights retain their own licenses.

## Installation

Get the installer from a trusted source and review the code before running it. The SHA-256 checksums in the Polkit dialog verify file integrity, not the author's identity. Run these commands as your desktop user in an unlocked Omarchy session. `omarchy plugin add` fetches the plugin; it does not run the Reactor installer.

```bash
omarchy plugin add https://github.com/alexbic/omarchy-reactor-ai-router.git
cd ~/.config/omarchy/plugins/alexbic.reactor-ai-router
```

**For Marketplace setup, use only the checkout created by Omarchy.** `ops/marketplace.py` refuses a separate manual checkout, a conflicting `reactorctl` or service, and the previous plugin ID. For a new manual installation, see [service setup](#подготовка-службы) and [panel setup](#установка-и-обновление-интерфейса). If you already have a manual installation, keep its [own update path](ops/ROLLBACK.md#обновление-нативной-установки). Do not install both: they share the plugin ID, command and service name.

### Choose who can connect

Choose **one** command pair. For your own `llama-server` and `llama-swap`, [select the native loader](#choose-the-model-loader-separately) **before** the first `install`.

Both `check` and `install` accept **at most one** access flag: `--local` or `--network`. `check` makes no changes. Without a flag, a first installation or an upgrade with no saved profile defaults to **Local**. Later updates keep the saved profile. If your version does not recognize these flags, stop rather than running the installer as root or installing the Helper by hand.

**Local — apps on this computer only.** Reactor listens on loopback (`127.0.0.1:19480`). You can copy the API URL and cURL examples. There is no Network Helper, network interface scan, VPN or Proxy UI, or remote API management.

```bash
python3 -B ops/marketplace.py check --local
python3 -B ops/marketplace.py install --local
```

**Network — allow remote access to be configured.** Use this pair instead. With your approval in the Polkit dialog, the installer sets up the system [Network Helper](docs/REMOTE_ACCESS.md#english-summary). This does **not** open a network port. Stay in Local mode or explicitly choose [VPN-only or HTTPS](docs/REMOTE_ACCESS.md#english-summary). An administrator must set up the HTTPS reverse proxy and certificates on the Reactor host.

```bash
python3 -B ops/marketplace.py check --network
python3 -B ops/marketplace.py install --network
```

**Interrupted installation.** If you decline the Polkit request, the installer does not prompt again automatically. The Reactor service may remain stopped. [Check the service and sockets](ops/ROLLBACK.md#проверка--verification) before retrying. To finish, rerun `check` and `install` with the desired profile explicitly selected (`--local` or `--network`). If a failed switch to Network left this installation's Helper behind and you want to stay on Local, rerun `install --local` and approve its removal in Polkit.

### Choose the model loader separately

Both profiles use Omarchy Local AI by default. To manage GGUF files and optional media engines directly, append `--native` to both commands on first installation. The access profile does not select models, enable or disable cloud providers, or change JEV or AUTO rules. Local limits **incoming connections**, not outgoing requests.

For example, run **this pair instead of the default installation** for Local with native engines on `PATH`. Substitute `--network` for `--local` on both lines for Network. If the binaries are not on `PATH`, append `--server /absolute/path/to/llama-server --swap /absolute/path/to/llama-swap` to both commands.

```bash
python3 -B ops/marketplace.py check --local --native
python3 -B ops/marketplace.py install --local --native
```

The installer keeps an existing `private/config.json`; repeating `install` with loader flags does not switch engines. This is still a Marketplace installation: use [Updates](#updates), not the [manual checkout procedure](#подготовка-службы).

Choose models in **Manage models**. Newly linked GGUF files start in manual mode. Enable AUTO in each model's settings and describe its job. In the default Omarchy mode installed text recipes start with editable generic AUTO descriptions. Large models still need to fit in memory.

Running `install` creates a private data directory, two local keys, a user systemd unit and a `~/.local/bin/reactorctl` link. It starts the service, enables the panel, creates or updates a user clone of Agents, enables that clone and may restart the shell. This changes the active Agents widget. It leaves system QML intact. Existing unrelated launchers, units and unrecognized edits to managed panel files stop installation. Back up a customized Agents clone before proceeding.

Open **Omarchy Agents → Reactor**. Choose the gear for settings or the terminal for Pi. Verify with `~/.local/bin/reactorctl models`. Local endpoints include `GET /v1/models`, `POST /v1/chat/completions` and stateless `POST /v1/responses` at `http://127.0.0.1:19480`.

### Hardware and providers

The dashboard reads CPU, DRM and available NVIDIA memory counters. Omarchy Local AI controls its own device placement. Native mode discovers CUDA, ROCm and Vulkan backends at pool startup. New GGUF links prefer a matched dedicated GPU, then integrated graphics, then CPU. Missing drivers or ambiguous cards can leave only CPU available. Restart after hardware changes. Manual `devices` rules override discovery. Memory estimates and GPU labels depend on the driver.

**Manage models → Cloud** lists supported providers detected through Agents. Codex and Claude Code need their respective signed-in CLIs. OpenRouter, DeepSeek, Fireworks, MiniMax, ZAI and Synthetic use compatible OpenCode and Pi integrations. A provider's presence in Agents alone does not guarantee a usable model catalog. Enable a model explicitly for owner use. Cloud grants pause on service restart. Reconnect from the panel. Cloud AUTO requires an explicit directive such as `Cloud: summarize this` and a participating model.

Cloud inference and JEV start off. Enabling JEV can send a filtered request excerpt and model descriptions to TypeSafe, including for loopback callers. Cloud executors can receive the conversation. Use `X-Reactor-Local-Only: 1` on every request from the start for local processing. Review the provider, download and privacy sections below before enabling optional services.

### Remote clients (Network profile only)

Apps on this machine can use `127.0.0.1:19480` without a token. **Never forward this port.** Legacy settings do not enable remote access. Choose **VPN-only** (up to 16 verified interface and IPv4/IPv6 address pairs at once) or **HTTPS** through a same-host reverse proxy targeting `127.0.0.1:19482`, never both. All remote addresses share one network Bearer token, including for `GET /v1/models`. It allows local models, not cloud execution or administration. AUTO can still use JEV. Rotating the token affects every remote client.

The **Access** label shows the active mode. Switching tabs only changes the view. Choose **Local**, an active **VPN** address or the external **Reverse Proxy** URL, then click **Copy** or **cURL**. Local and cloud executors are configured independently of incoming access. Selecting an address does not change client permissions.

Open **Settings** on the active VPN or Reverse Proxy tab to copy the token separately. The copied command reads `REACTOR_TOKEN` on the client; never paste the secret into the command. For local-only processing, add `-H 'X-Reactor-Local-Only: 1'` to each chat request; the panel does not add it. See the [client example and remote checks](docs/REMOTE_ACCESS.md#client-curl).

**VPN → Settings** shows the [saved UFW rule](docs/REMOTE_ACCESS.md#optional-ufw-rule) if UFW is already enabled and its files are readable. Refreshing the saved rule (`firewall-info`) requires no elevation and does not check the kernel. **Add rule** and **Remove rule** cover one active VPN interface and IPv4 address at a time. The rule allows TCP from the entire directly connected private subnet through that interface to the selected address and API port.

Reactor accepts edits only for simple, compatible configurations on the verified Arch UFW 0.36.2 build (pinned SHA-256 checksums) with system Python 3.14 and `iptables-nft`. After panel confirmation and Polkit approval, Reactor takes UFW’s native lock, rechecks the VPN and active listener, and compares the live input chain with the saved rules. It changes one live IPv4 rule with `iptables`, then atomically replaces `user.rules` with only that entry changed. It does not reload UFW or change IPv6.

Do not edit rules in parallel. **A failed edit is not a rollback.** After an addition, access may already be allowed by the kernel (`live-only`). After a removal, the saved rule may bring access back (`saved-only`). In **VPN → Settings**, choose [Check both](docs/REMOTE_ACCESS.md#ufw-after-an-error) with Polkit (`firewall-check`). If Reactor can verify the interrupted edit and you still want it, select **Finish adding** or **Finish removing** and confirm again in the panel and Polkit. This changes only the file. Otherwise ask an administrator instead of repeating the edit.

**Rule saved** does not prove connectivity. Remove an unneeded rule **before disconnecting the VPN, switching modes or uninstalling**. These actions do not remove it. Never reopen access just for cleanup.

Use `reactorctl network-info` to find eligible pairs. `reactorctl network-add vpn:<name>:<ip>` adds one from Local mode or VPN-only, `reactorctl network-remove vpn:<name>:<ip>` removes one, `reactorctl network-on vpn:<name>:<ip>` replaces the selection and `reactorctl network-off` clears it. A failed check removes only the affected pair. Losing or removing the last one returns Reactor to Local mode. New and returning addresses require explicit selection. Neither direct LAN nor wildcard binding is allowed.

**ZeroTier.** On Linux, ZeroTier may run under a dedicated `zerotier-one` account. ZeroTier TAP requires the Helper. If the direct CLI query fails, the Helper can use the [root-only `reactor-zt-status.socket`](docs/REMOTE_ACCESS.md#zerotier-status-bridge). A returned denial is final; bridged networks are not eligible. Reactor only offers verified devices. Do not copy the ZeroTier token or change its file permissions.

**Tailscale and userspace NetBird** require more than CLI status, even with the [Linux systemd Helper](docs/REMOTE_ACCESS.md#english-summary). The provider’s local Unix socket must identify a UID 0 daemon whose TUN descriptor in `/proc` names the same interface. This check does not apply to native WireGuard or ZeroTier TAP.

The sandboxed Helper has no capabilities, so Linux may block it from reading a more privileged daemon’s `/proc` entries. `ready` confirms a valid snapshot, not TUN verification. Reactor omits unverified pairs and closes their listeners. Do not grant extra privileges or weaken the sandbox.

Reactor runs unprivileged and polls local state, not remote peers. Helper snapshots can be up to 4 seconds old, so IP loss may not show up immediately.

### Switch access profiles

- To pause remote access, choose **Local → Disable network access** or run `reactorctl network-off`. This closes the remote listeners but keeps the Network profile and Helper. Select a route again when needed.
- To switch profiles, repeat the matching `check` and `install` pair above. From Network, `install --local` clears remote bindings and asks for Polkit approval to remove only the Helper managed by this installation. Returning to Network does not restore the old routes. Model and provider settings are preserved. The installer does not overwrite or remove a third-party or manually installed Helper.

### Migrating the pre-release ID

The plugin ID is now `alexbic.reactor-ai-router`. For a manual installation under `~/Projects`, follow the [native update steps](ops/ROLLBACK.md#обновление-нативной-установки). The installer backs up the recognized old panel and updates the settings shortcut. If you installed the pre-release **Git checkout** under `io.github.alexbic.reactor-ai-router`, use its removal instructions before updating it, then add the new ID using the installation steps above. Preserve the external data directory. Do not install both IDs. The service name, API routes and Agents provider ID stay the same.

### Updates

**Legacy LAN or wildcard listener?** Before updating, [disable access with the old installed CLI, stop your matching user service and verify the old port](ops/ROLLBACK.md#legacy-lan). Updating the checkout and running `check` do not stop the old service. If setup fails, check the port again. The new panel is not proof of closure. Complete `install` below.

For Marketplace installations, including `--native`, finish requests and downloads first. Stop at the first error. Network updates also require Polkit approval and can restore previously active listeners after a clean restart. To keep them closed in Network, [review UFW rules](ops/ROLLBACK.md#сначала-проверьте-сеть--check-remote-access-first) and run `reactorctl network-off` before updating.

```bash
omarchy plugin update alexbic.reactor-ai-router
cd ~/.config/omarchy/plugins/alexbic.reactor-ai-router
python3 -B ops/marketplace.py check
python3 -B ops/marketplace.py install
```

Check `reactorctl status`: `accessProfile` is the installation profile, `network.mode` the active access mode, and `loader` the model loader. Verify each expected address after restart. The commands above keep the saved access profile, model and provider settings, and loader choice. A legacy setup without an access profile starts in Local. Marketplace paths for `private/`, `runtime/` and `.venv/` below are relative to `~/.local/share/omarchy-reactor-ai-router/`. Keep runtime binaries and symlinks outside the plugin checkout. The manual developer installation instead stores those directories beside the source.

## Removal

Stop model requests and downloads first. Remove any unneeded UFW rules from **VPN → Settings** while the corresponding addresses are still active. Disable any dedicated reverse proxy separately. Run `remove` without installation flags. Back up any Agents customizations you want to keep.

```bash
cd ~/.config/omarchy/plugins/alexbic.reactor-ai-router
python3 -B ops/marketplace.py remove
```

Continue only after `remove` succeeds. If the Agents clone existed before setup, restore your backup. If the installer created it, switch back to the built-in panel:

```bash
omarchy plugin disable "$USER.agents"
omarchy plugin enable omarchy.agents
```

Finally, remove the plugin checkout:

```bash
cd ~
omarchy plugin remove alexbic.reactor-ai-router
```

`remove` stops and disables the matching service and removes its unit, matching command and icon links, and its own system Helper (with Polkit approval). It leaves manually installed or third-party components alone. If removal fails, resolve the error before removing the plugin checkout. `remove` does not disable the Agents clone or restore the built-in panel. The clone, private data, keys, generated media, downloaded weights and model links remain on disk. Review them locally before deleting anything. Never remove a shared model directory or another plugin's files.

## Руководство на русском

Reactor 0.10.0 добавляет в **Omarchy Agents** управление моделями и единый локальный API для Pi и других клиентов. Выберите модель вручную или доверьте выбор AUTO. Проект распространяется по [лицензии MIT](LICENSE).

Встроенная панель Agents должна быть установлена заранее. Если её файлов нет, установщик Reactor остановится до внесения изменений. Используйте установщик только из доверенного источника: контрольные суммы SHA-256 в окне Polkit подтверждают целостность файлов, но не личность автора.

Для новой установки из каталога выполните [команды из раздела Installation](#installation) от обычного пользователя в разблокированном сеансе Omarchy. Требования перечислены в [Requirements](#requirements). После `omarchy plugin add` перейдите в `~/.config/omarchy/plugins/alexbic.reactor-ai-router`. Только из этой копии запускайте `python3 -B ops/marketplace.py check`, затем `python3 -B ops/marketplace.py install`. До первого `install` выберите [загрузчик](#choose-the-model-loader-separately). Для обеих команд выберите один и тот же флаг входящего доступа или не указывайте ни одного:

- **`--local`** — только приложения на этом компьютере. Без Helper, опроса сетевых интерфейсов, настроек VPN и Proxy и управления удалённым API. Локальный адрес и примеры cURL можно копировать.
- **`--network`** — установщик с вашего согласия в Polkit ставит системный Helper. Сетевой порт сам по себе не открывается. Выберите [VPN-only или HTTPS через обратный прокси](docs/REMOTE_ACCESS.md) либо оставьте режим Local.

**Если установка прервалась.** После отказа в Polkit установщик не повторяет запрос автоматически. Служба Reactor может остаться остановленной. До повтора [проверьте службу и сокеты](ops/ROLLBACK.md#проверка--verification). Чтобы завершить установку, повторите `check` и `install`, явно указав нужный профиль (`--local` или `--network`). Если после неудачного перехода на Network остался Helper этой установки и вы хотите остаться на Local, повторите `install --local` и подтвердите удаление Helper в Polkit.

Без флага при первой установке и при обновлении старой версии без профиля действует **Local**. Дальнейшие обновления сохраняют профиль. Смена профиля сохраняет настройки моделей и провайдеров. Облако, JEV и AUTO настраиваются независимо от входящего доступа. Для [локальной обработки запросов](#локальный-режим-и-конфиденциальность) одного профиля Local недостаточно.

Загрузчик тоже выбирается отдельно. По умолчанию Reactor использует текстовые модели Omarchy Local AI. Для GGUF, поиска открытых весов и локальных генераторов при первой установке [добавьте `--native` к обеим командам](#choose-the-model-loader-separately) с любым профилем. Нужны исполняемые файлы `llama-server` и `llama-swap` в `PATH` или явные пути `--server` и `--swap` в обеих командах. Если `private/config.json` уже есть, эти флаги не меняют загрузчик. В этом режиме `autoDevices` при пустом `devices` подбирает правила при запуске пула, без перезаписи настроек на диске. В интерфейсе показываются также устройства, для которых у движка нет подходящего драйвера.

При установке из каталога пути `private/`, `.venv/` и `runtime/` отсчитываются от `~/.local/share/omarchy-reactor-ai-router/`. При ручной установке они отсчитываются от корня проекта. Не совмещайте два варианта. Для удаления версии из каталога см. [инструкцию по удалению](ops/ROLLBACK.md#удаление-из-каталога--marketplace-removal).

**Старая версия слушает LAN-адрес или `0.0.0.0`?** До обновления [отключите доступ прежней установленной командой, остановите свою службу и проверьте старый порт](ops/ROLLBACK.md#legacy-lan). Обновление исходников и `check` не останавливают прежнюю службу. При отказе установки снова проверьте порт. Новая панель не доказывает, что он закрыт.

Для [обновления из каталога](#updates), в том числе с `--native`, дождитесь окончания запросов и загрузок, обновите плагин и снова выполните `check` и `install` без флагов. При ошибке остановитесь. В профиле Network понадобится подтверждение Polkit. После штатного перезапуска сетевой доступ может восстановиться. Чтобы оставить его закрытым в профиле Network, до обновления [проверьте правила UFW](ops/ROLLBACK.md#сначала-проверьте-сеть--check-remote-access-first) и выполните `reactorctl network-off`. После запуска проверьте `reactorctl status`: `accessProfile` — профиль установки, `network.mode` — режим доступа, `loader` — загрузчик, а верхнее поле `mode` — выбор модели.

- [Подготовка службы](#подготовка-службы) и [установка панели](#установка-и-обновление-интерфейса)
- [Управление моделями](#управление-моделями), [поиск GGUF](#поиск-на-hugging-face) и [медиамодели](#локальные-медиамодели)
- [Локальный режим](#локальный-режим-и-конфиденциальность), [JEV](#jev-и-резервный-выбор) и [выбор модели](#выбор-модели)
- [API для приложений](#подключение-локальных-приложений), [удалённый доступ через VPN или HTTPS](docs/REMOTE_ACCESS.md), [Responses API](#responses-api) и [переход с Docker](ops/ROLLBACK.md#переход-с-docker--migrating-from-docker)

## Подготовка службы

**Только для отдельной ручной копии исходников.** Ниже описана подготовка пользовательской службы без `ops/marketplace.py`. Этот установщик не работает в ручной копии и не заменяет чужую службу или `reactorctl`. Для штатной установки из каталога пропустите раздел: службу и панель настроит `install`.

**Manual setup (not Marketplace `--native`).** In a fresh checkout at the path used by the [user unit](ops/omarchy-reactor-ai-router.service), run the blocks below in order. Stop on error or if a service or link belongs to another installation. After creating the environment, copy the [CPU example](examples/config.cpu.json) to `private/config.json` with mode `0600` and set `server`, `swap`, `weights` and `file` for your own engines and GGUF. Create the two keys, check the panel, install the unit, wait for startup and verify the model ID before [installing the panel](#установка-и-обновление-интерфейса). This setup defaults to Local; the panel installer does not install the Helper or select Network. For an existing checkout use [manual updates](ops/ROLLBACK.md#обновление-нативной-установки).

Если служба уже настроена, см. [обновление нативной установки](ops/ROLLBACK.md#обновление-нативной-установки). Для первой установки понадобятся Omarchy с Agents, Pi, Python 3.11 или новее с venv и pip, а для нативного пула — совместимые исполняемые файлы `llama-server` и `llama-swap`. Установщик панели не ставит ни движки, ни Helper. Конфигурацию службы нужно создать отдельно. Без `private/access-profile` служба запускается в Local. Ни Helper, ни `private/network.json` сами по себе не включают Network.

Для новой установки используйте каталог из [пользовательского юнита systemd](ops/omarchy-reactor-ai-router.service). Сначала убедитесь, что ссылка `~/.local/bin/reactorctl` и юнит не принадлежат другой установке. При любой ошибке остановитесь.

```bash
git clone https://github.com/alexbic/omarchy-reactor-ai-router.git ~/Projects/omarchy-reactor-ai-router
cd ~/Projects/omarchy-reactor-ai-router
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
install -d -m 700 private
mkdir -p ~/.local/bin ~/.config/systemd/user
ln -s "$PWD/reactorctl" ~/.local/bin/reactorctl
```

Если ссылка или файл `~/.local/bin/reactorctl` уже существует, проверьте его назначение перед обновлением. Добавьте `~/.local/bin` в PATH, если команда недоступна в терминале.

В новой копии создайте `private/config.json` по [примеру для CPU](examples/config.cpu.json): `install -m 600 examples/config.cpu.json private/config.json`. Не перезаписывайте существующую конфигурацию. Замените пути к обоим движкам и каталогу весов. Поле `file` задаёт путь к существующему GGUF относительно `weights`. Для первой проверки выберите модель, которая помещается в оперативную память. В примере один участник AUTO с контекстом 8192 токена и без инструментов. Для GPU дополнительно нужны правила сопоставления в `devices`.

Службе нужны два разных локальных ключа длиной не менее 32 символов. Следующая команда создаёт только отсутствующие файлы и не печатает их содержимое. Существующие ключи сохраните.

```bash
(
  set -eu
  umask 077
  set -C
  for key in private/api.key private/pair.key; do
    if [ ! -e "$key" ] && [ ! -L "$key" ]; then
      .venv/bin/python -c 'import secrets; print(secrets.token_hex(32))' > "$key"
    fi
  done
)
```

После подготовки файлов проверьте совместимость панели и установите юнит. При другом расположении проекта сначала измените пути в копии юнита.

```bash
python3 -B ops/agents_panel.py check
install -m 644 ops/omarchy-reactor-ai-router.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now omarchy-reactor-ai-router.service
```

Дождитесь готовности службы и проверьте каталог:

```bash
reactorctl models
```

Если виден только `auto`, проверьте наличие файла модели и выбранное устройство. Когда появится профиль, переходите к [установке панели](#установка-и-обновление-интерфейса).

## Как пользоваться

Откройте **Omarchy Agents → Reactor**. Шестерёнка открывает настройки маршрутизации, значок терминала запускает Pi с текущим выбором. С клавиатуры выберите строку Reactor и нажмите **Enter** для Pi или **←**, затем **Enter** для настроек. Кнопка **← Назад** внизу слева и клавиша **Esc** возвращают на один уровень. На главном экране **Esc** закрывает настройки. В открытом Pi команда `/model` позволяет выбрать **AUTO** или конкретную модель. Для переключения по кругу нажмите **Ctrl+P**.

Нажмите на значок со счётчиком под поиском, чтобы отфильтровать модели. Список учитывает название и все отмеченные функции одновременно. Повторное нажатие снимает один фильтр, **Сбросить** очищает также поиск. Число под значком показывает, сколько моделей с этой функцией подходит при остальных условиях. Название функции видно при наведении. Фильтры влияют только на список, выбор исполнителя и правила AUTO не меняются.

Наведите указатель на строку модели, чтобы увидеть её возможности. Значок документа означает текст, ◆ — заявленную поддержку инструментов, глаз — анализ изображений, пейзаж — генерацию изображений, камера — видео, динамик — аудио. Ноль означает, что при текущих условиях нет доступных профилей с этой функцией. Проектор BlackFrost сам по себе не включает приём изображений.

Галочка ✓ слева от названия отмечает модель по умолчанию или AUTO. Точка ● отмечает недавно использованную модель по таймеру простоя. Это оценка, загрузка в память не гарантирована. Число K относится к контексту. Сверху отображаются обнаруженные графические устройства и CPU. У каждого устройства видны занятая и общая память, процент и шкала. Цветной участок соответствует строке процесса модели, серый остаток — прочей занятой памяти. При большом количестве моделей блок прокручивается отдельно.

В **Omarchy Agents** под Reactor отображаются доступные GPU, iGPU, eGPU и CPU. Полоса и процент показывают занятость памяти устройства (VRAM) или всей системы (RAM). Символ ▶ отмечает модель с активным запросом, ● — загруженную модель, ○ — отсутствие обнаруженных моделей. Справа от каждой модели показан её расход памяти. При наведении видны полное имя и подробности измерения. Пока открыт список Agents, `reactorctl devices` обновляет данные раз в две секунды. Сводка не записывается в статистику провайдеров.

Для процессов llama.cpp и распознанных локальных загрузчиков служба читает [счётчики DRM](https://docs.kernel.org/gpu/drm-usage-stats.html) в `/proc/<pid>/fdinfo` пользователя. VRAM означает видеопамять, GTT показывается отдельно и может использовать системную RAM. RSS показывает резидентную память процесса CPU-модели, включая его служебные данные. Общая загрузка RAM вычисляется из MemAvailable. Объёмы могут пересекаться. Выделенная память при отсутствии счётчика резидентной памяти отмечена ≈. Без доступа к измерениям служба не подставляет размер файла весов. Для NVIDIA используется установленная утилита nvidia-smi. Опрос выполняется при открытой панели и запросах локального статуса. Состав графических устройств определяется заново, изменение топологии для вычислений требует перезапуска службы.

Для AMD используется признак APU, для внешних карт — признаки съёмного PCI-устройства. Если платформа не сообщает о внешнем подключении, в локальной записи соответствующего устройства в `private/config.json` можно указать `"external": true`. Это влияет только на подпись.

```bash
reactorctl status
reactorctl models
reactorctl select auto
reactorctl chat
reactorctl agent
reactorctl ask --model auto 'Поясни, что такое VRAM'
reactorctl ask --model demo-cpu 'Напиши короткий пример на Python'
```

В последней команде замените `demo-cpu` на ID из `reactorctl models`. Для длинного текста используйте stdin с `reactorctl ask`, чтобы он не попал в аргументы процесса. Команда `reactorctl cancel ID` отменяет активный запрос из `reactorctl status`. Остановка ожидания ответа не гарантирует мгновенную выгрузку уже начавшей загружаться модели.

## Omarchy Agents

Служба автоматически объявляет Reactor отдельной строкой. Окно настроек загружается по запросу. Отдельного значка Reactor в трее и на панели нет.

В покое строка показывает режим, при обработке — имя модели и число дополнительных активных запросов. При паузе JEV отображается `AUTO · JEV → Local`. Наведите указатель на режим для просмотра количества текстовых профилей, профилей с инструментами и успешно завершённых запросов с запуска службы. Эта интеграция не меняет агента по умолчанию и не выполняет сетевое сопряжение.

Reactor обновляет только собственную запись `$XDG_STATE_HOME/omarchy/agents/usage/reactor.json` (по умолчанию в `~/.local/state`). При штатной остановке она становится неактивной. Запись не содержит ключей, заданий, описаний или ответов. Число запросов не прибавляется к статистике сессий и токенов других агентов. В пользовательской копии Agents строка Reactor отмечена монохромным логотипом.

### Запуск Pi из Agents

Нажмите значок терминала справа от Reactor или выберите строку с клавиатуры и нажмите Enter. Выполняется `reactorctl pi`. Pi открывается в `~/Work`, при отсутствии каталога — в домашнем. Настройка в панели задаёт начальную модель. Команда `/model` меняет её только для текущей сессии Pi. При смене модели Pi включает или отключает инструменты согласно возможностям профиля. Для AUTO инструменты доступны, если хотя бы один участник разрешает задачи с инструментами. Запускайте Pi только в доверенном каталоге. Для сеанса без инструментов используйте `reactorctl chat`.

В `/model` Pi показывает источник рядом с названием модели, например `glm-4.7-flash · (local) [reactor]` или `codex-gpt-6.2-sol · (codex) [reactor]`. Метка `(claude)` означает прямое подключение Anthropic, а `(openrouter)` — доступ через OpenRouter. В строке `Model Name` остаётся ID модели. В `GET /v1/models` поле `name` содержит полный маршрут, например `codex-gpt-6.2-sol (reactor -> codex)`. В запросах используйте прежний `id`.

Pi читает каталог при запуске. После обновления плагина, изменения состава моделей или набора доступных инструментов откройте новый терминал Reactor. Приоритеты, описания и допуск к AUTO сервер проверяет при каждом новом запросе.

### Установка и обновление интерфейса

Только для ручной установки: выполните из корня проекта в разблокированном сеансе Omarchy. При установке из каталога этот шаг выполняется автоматически. Требуются установленный Pi, работающая служба Reactor и исполняемый файл `~/.local/bin/reactorctl`. Команда `check` проверяет совместимость без изменений. Для установки обеих частей интерфейса достаточно одной команды `install`.

```bash
python3 -B ops/agents_panel.py check
python3 -B ops/agents_panel.py install
```

Если файлов встроенной панели Agents нет, установщик останавливается до внесения изменений. Если панель установлена, но выключена, пользовательская копия занимает её место автоматически.

Установщик включает панель настроек, создаёт или обновляет пользовательскую копию Agents через механизм `omarchy plugin clone` и возвращает скрытую строку Reactor. При миграции он сохраняет прежний виджет в `~/.config/omarchy/reactor-backup-*/`. При изменении кода интерфейса установщик перезапускает оболочку. Копирование одной папки `plugin/` не подключает действия в Agents.

В Omarchy Agents монохромный значок Reactor занимает ту же ячейку, что и у соседних агентов. Цвет меняется вместе с фоном панели по тем же правилам, что у Codex и Local AI. В настройках значок принимает цвет заголовка. Все три SVG находятся в `plugin/assets/`. Установщик регистрирует основной и монохромный значки для окна Pi в `$XDG_DATA_HOME/icons/hicolor/scalable/apps/` (по умолчанию `~/.local/share/icons/hicolor/scalable/apps/`) под именами `org.omarchy.reactor` и `org.omarchy.reactor-symbolic`.

Пользовательская копия `~/.config/omarchy/plugins/$USER.agents` сохраняется при обновлениях системы. Для возврата к системной панели [восстановите Agents](ops/ROLLBACK.md#возврат-панели--restore-agents). Копия останется на диске. Системная панель показывает статус Reactor без наших кнопок. При изменениях исходного кода Omarchy снова выполните `check` перед обновлением. Установщик останавливается при неизвестных изменениях в заменяемых файлах.

## Папка Reactor и внешние GGUF

Откройте **Omarchy Agents → Reactor → ⚙ → Управление моделями** и нажмите шестерёнку справа вверху. По умолчанию рабочая папка — `~/.models`. Сохраните туда свой GGUF и нажмите значок **Обновить** рядом с шестерёнкой. Кнопка **Выбрать…** открывает список папок. Можно также ввести путь вручную. Нажмите **Применить**, затем **Модели из этой папки**, чтобы видеть только содержимое выбранной папки. **Вернуть ~/.models** восстанавливает исходную папку. Смена влияет на поиск и новые симлинки. Существующие файлы, ссылки и профили остаются на месте. Для теста одной модели добавьте её и выберите по имени. AUTO останется без изменений.

Вкладка **Локальные** показывает найденные GGUF, в том числе из LM Studio, каталогов llama.cpp, Hugging Face, llama-swap и манифестов Ollama. Reactor читает заголовки файлов и доступные службе каталоги. Для нестандартных мест подходят переменные окружения службы `OLLAMA_MODELS`, `LLAMA_CACHE`, `LLAMA_ARG_MODELS_DIR`, `HF_HUB_CACHE` и `LLAMA_SWAP_CONFIG`. У llama-swap учитываются явные абсолютные пути к GGUF в аргументах `-m` и `--model`. Команды из YAML не запускаются. Для Ollama читается основной слой GGUF, шаблоны и параметры Ollama не переносятся.

**Включить** показывает путь при первом подключении внешнего файла. При подтверждении Reactor использует собственный файл или создаёт симлинк на внешний GGUF в рабочей папке. Одна и та же пара устройства и inode считается один раз. Отдельные копии с одинаковым содержимым могут отображаться отдельно. Счётчик ссылок отделён от размера весов. Проекторы, разбитые на части GGUF и некоторые архитектуры для изображений исключены из списка. Чтение заголовка не гарантирует совместимость с движком. Встроенный загрузчик Omarchy сохраняет свои файлы в собственном хранилище.

Новый профиль получает контекст 8K и ручной выбор. Reactor выбирает сопоставленный GPU, затем iGPU и при отсутствии обоих использует CPU. Дождитесь завершения активных запросов перед изменениями локальных моделей. Подключение нескольких новых GGUF выполняется с одним перезапуском локального llama-swap. Обычное выключение модели сохраняет файлы, ссылки и настройки в `private/library.json`. Модель перестаёт принимать новые запросы. Ранее загруженные веса освобождаются по правилам простоя.

```bash
reactorctl source-folder ~/Models/test
reactorctl source-list
reactorctl source-link ID
reactorctl source-unlink ID
reactorctl source-folder ~/.models
```

## Управление моделями

Откройте **Omarchy Agents → Reactor → ⚙ → Управление моделями**. Флажок слева от поиска выбирает весь результат поиска, флажок рядом с заголовком — соответствующую группу, флажок в строке — одну модель. Внизу появятся действия со счётчиками. Каждое применяется только к подходящим строкам. За один раз можно обработать до 64 моделей. Перед групповым действием проверьте список. Поиск и смена вкладки сбрасывают выбор.

- **Локальные** сгруппированы по каталогам. Одноимённые варианты в одном каталоге собраны под общим заголовком. У каждого своя папка или метка ревизии, размер и переключатель. Наведите указатель на строку имени, чтобы увидеть ID и путь. **Включить** подключает файл или возвращает прежний профиль. **Выключить** сохраняет его настройки, веса и ссылки. Для моделей из других приложений и вручную добавленных файлов доступны только эти два действия. **Удалить** появляется только у подтверждённых загрузок Reactor. При смешанном выборе проверьте список файлов перед подтверждением. Служба повторно сверяет их с `private/downloads.json`. Изменённые файлы, чужие симлинки и файлы с несколькими жёсткими ссылками не удаляются.
- **Открытые веса** показывают встроенную подборку из `src/reactor/open_weights.json` и позволяют искать публичные GGUF на [Hugging Face](https://huggingface.co/models?library=gguf). Без явного поиска подборка работает автономно.

### Поиск на Hugging Face

Введите `blackfrost abliterated`, имя автора или модели и нажмите **Искать на HF** или Enter. Можно оставить запрос пустым и искать по фильтрам. Поиск понимает варианты `Black Frost` и `Блэк Фрост`. Первое слово названия участвует в поиске Hugging Face, остальные уточняют совпадения по названию и тегам. Квантизация в запросе, например `Blackfrost Q4_K_M`, проверяется по именам файлов. Кнопка **На диске** показывает число локальных совпадений по тексту запроса и открывает их без повторного скачивания. Для прямого доступа к репозиторию вставьте `автор/модель` или ссылку вида `https://huggingface.co/автор/модель`. Прямая ссылка открывает выбранный репозиторий независимо от тегов и сортировки.

- Выберите задачу и способность, например «Код» и «Рассуждения». Эти фильтры используют теги авторов на Hugging Face. Отсутствие тега может скрыть подходящую модель. Метки не гарантируют поддержки соответствующих функций движком или API Reactor.
- Рядом с размером файла указана дата создания репозитория GGUF на Hugging Face (UTC). Она может отличаться от даты выпуска исходной модели. Если дата неизвестна, отображается «—».
- Выберите порядок по скачиваниям, лайкам, трендам или дате обновления. Нажмите **Искать на HF**. Поиск отправляет каталогу название и выбранные параметры, без ключей, диалогов и списка локальных файлов. За один поиск просматриваются первые 100 репозиториев, по шесть за раз. Кнопка **Показать ещё** добавляет следующую группу.
- Укажите квантизацию, нижнюю и верхнюю границы размера файла в GiB. Эти фильтры применяются сразу к уже найденным вариантам. Квантизация определяется по имени файла. Размер весов на диске отличается от расхода памяти при запуске. **Сбросить фильтры** возвращает встроенную подборку.
- Для загрузки подходят отдельные файлы GGUF с известной ревизией, размером и SHA-256, до 256 вариантов на репозиторий. Проекторы и файлы, разбитые на части, пропускаются. Файлы с совпадающими именами и размерами в известных папках отмечены как загруженные.

**Загрузить** показывает список, общий размер и рабочую папку (по умолчанию `~/.models`, меняется шестерёнкой). Файлы загружаются последовательно после подтверждения. Reactor проверяет свободное место, контрольную сумму и заголовок GGUF. Существующий файл не перезаписывается. При отмене остаются уже завершённые загрузки. Загруженные модели нужно включить во вкладке «Локальные». Для установки рецептов самого Omarchy используйте его каталог в Agents.

### Облачные модели и разрешения

**Облачные** сгруппированы по провайдерам Omarchy Agents. **Включить** даёт доступ только запросам владельца. При первом подключении или смене аккаунта требуется подтверждение. Провайдер может получить всю переписку, применяются тарифы аккаунта. **Выключить** приостанавливает доступ, сохраняя модель и параметры AUTO. Обозначения ✓ и Ⅱ показывают включённые и сохранённые выключенные модели. **Выключить все** и **Включить сохранённые** управляют набором целиком. После перезапуска облачные модели остаются сохранёнными и выключенными. Выбор хранится в `private/cloud-models.json`, параметры AUTO в `private/auto.json`.

- Для **Claude** Reactor получает каталог выбранного в Agents аккаунта через `omarchy-agent-account-exec claude`. Установленный Claude Code возвращает точные ID. Одинаковые модели под разными псевдонимами показываются один раз. Если CLI не сообщает размер контекста, Reactor ограничивает его 32K. Для разрешённых облачных текстовых запросов используется тот же CLI во временной папке с отключёнными инструментами, MCP и сохранением сеанса. Reactor не читает OAuth-токены Claude. После смены аккаунта заново подтвердите доступ к модели.
- Для **Codex** используется локальный кэш выбранного аккаунта. Для OpenRouter, DeepSeek, Fireworks, MiniMax, ZAI и Synthetic используется интеграция Omarchy и OpenCode по ключу через Pi. Для Synthetic нужен локальный кэш каталога OpenCode. Любой новый облачный провайдер должен поддерживать подключение через Omarchy Agents.
- Выключение облачной модели блокирует новые обращения. Уже начатый запрос может завершиться. Для управления из терминала используйте `reactorctl source-pause ID`, `reactorctl disconnect`, `reactorctl source-resume ID` или `reactorctl source-resume` для всего списка.
- Новые модели доступны для ручного выбора. Для включения в AUTO добавьте описание и разрешите участие в карточке. Для облачного AUTO нужны включённый профиль, ключ владельца и явная команда в начале текущей реплики. Например, `Облако: переведи письмо`, `Используй облако: проверь код`, `Codex: предложи патч` или `Claude: сократи текст`. Двоеточие обязательно. Команда действует один раз. Упоминания в середине сообщения, история, ключевые слова и рекомендация JEV доступа не дают. В режиме AUTO облачные профили исключаются до обращения к JEV, если команда отсутствует. При явной команде провайдер получает историю диалога. При наличии вызовов инструментов в истории облако заблокировано, начните чистый диалог. Если провайдер недоступен или нет прав владельца, явный запрос в облако отклоняется. Ручной выбор облачной модели владельцем остаётся отдельным разрешением.

Команда `reactorctl source-list` показывает каталог для добавления. После обновления списка используйте `reactorctl source-add ID` для установленной локальной модели, `reactorctl source-allow ID` для разрешения облачной и `reactorctl source-remove ID` для удаления из роутера. Добавленные профили сразу появляются в `/v1/models` для соответствующих прав доступа. В Pi откройте новый сеанс.

## Адрес и настройки AUTO в виджете

Для прямого открытия настроек из командной строки используйте `omarchy-shell shell summon alexbic.reactor-ai-router '{}'`.

В профиле **Local** можно скопировать локальный адрес API или пример cURL. В профиле **Network** строка **Доступ** показывает действующий режим. Переключение вкладок **Локально**, **VPN** и **Reverse Proxy** меняет только вид панели. Для выбранного адреса нажмите **Копировать** или **cURL**. Если активны несколько VPN-адресов, выберите нужный в поле **VPN-адрес**. Для прокси используйте внешний HTTPS-адрес.

Все локальные и облачные исполнители настраиваются независимо от входящего доступа. Выбор адреса не меняет права клиента. Как включить или отключить доступ для других устройств, см. в разделе [Внешние клиенты](#внешние-клиенты).

В разделе **cURL** выберите список моделей (GET) или запрос к чату (POST). Для чата задайте локальную модель или AUTO, текст и при необходимости включите потоковый ответ SSE. Выбор влияет только на пример. Кнопка **Скопировать команду** помещает команду в буфер, запуск происходит в вашем терминале. Локальная команда работает без токена. Текст запроса может сохраниться в истории терминала. Не вставляйте в команду секреты, в том числе сетевой токен.

Для скопированных команд нужен curl 7.76.0+ для локального GET, 7.82.0+ для локального POST (`--json`) и **8.3.0+ для VPN или HTTPS** (`--variable`, `--expand-header`). Для сети задайте `REACTOR_TOKEN` [на клиенте](docs/REMOTE_ACCESS.md#curl-на-клиенте). Если выбранный адрес исчез, укажите действующий адрес заново. Панель не добавляет `X-Reactor-Local-Only: 1`: для обработки без JEV и облака добавьте `-H 'X-Reactor-Local-Only: 1'` к каждому запросу чата.

Первая строка списка **AUTO** показывает количество участников и общее число профилей. Нажмите на название, чтобы выбрать автоматический режим. В разделе **Настроить** видны только модели с включённым AUTO. Кнопка с приоритетом открывает правила модели.

После включения модели в разделе **Управление моделями** старые фильтры сбрасываются, а модель появляется сразу под **AUTO**. Для поиска можно ввести имя файла без расширения или ID. В подсказке локальной модели указан размер основного файла весов, если он известен. У импортированных моделей там же виден ID для API. Новые модели доступны для ручного выбора, участие в AUTO включается отдельно.

В общем списке нажатие на название модели выбирает её вручную. Кнопка **AUTO 83 ›** или **Вручную ›** справа открывает редактор. Включите компактный переключатель **AUTO** справа от названия модели, чтобы открыть описание для JEV и правила выбора. Заполните описание, выберите типы задач и сохраните. Счётчик над описанием показывает длину сохраняемого текста. Когда остаётся 32 символа или меньше, счётчик и рамка меняют цвет. При 320 символах описание можно сохранить. При превышении лимита редактор показывает, сколько символов нужно убрать, и сохраняет весь черновик в поле до исправления. Выключение AUTO сохраняет прежние правила и описание для повторного включения. Можно настроить приоритет от 0 до 100 и ключевые слова через запятую. Сброс возвращает значения из конфигурации профиля. Правки хранятся в `private/auto.json`.

Описания видны в списке AUTO и в редакторе при включённом AUTO. Для переноса из llama-swap в список `models` нативной конфигурации запустите из корня ручной установки `.venv/bin/python ops/import_descriptions.py /путь/к/config.yaml`. Для нативного загрузчика из каталога запускайте скрипт из копии плагина через `~/.local/share/omarchy-reactor-ai-router/.venv/bin/python`. Скрипт не предназначен для `loader=omarchy` без `models`. Проверьте список и добавьте `--apply` для записи. Импорт читает только поле `models.<id>.description` у совпавших ID, сохраняет флаги ручного выбора и пропускает отредактированные профили. После импорта перезапустите службу при отсутствии активных запросов.

AUTO определяет задачу по последней реплике пользователя. Затем проверяет допуск профилей, возможность вызвать инструменты, объём контекста и доступность памяти. При резервном выборе совпадение по ключевым словам имеет преимущество перед приоритетом. Сравнение идёт по подстроке без учёта регистра. При равном приоритете учитываются уже загруженные модели, а для коротких запросов также CPU и iGPU. Ручной выбор по ID не зависит от допуска к AUTO.

Для проверки без отправки запроса модели выполните `reactorctl explain "Напиши функцию на Python"`. Команда показывает резервный выбор для владельца с учётом доступной памяти. Запросы к JEV и исполнителям не выполняются. Для проверки облачных правил используйте `reactorctl explain "Облако: переведи письмо"`.

Пример одиннадцати карточек с полными описаниями, типами задач, приоритетами и ключевыми словами доступен в [examples/auto-roles.json](examples/auto-roles.json). Это пример для конкретного набора моделей. При установке плагина он не активирует профили и не даёт разрешений на облако.

| Задача | Участник | Примеры запросов |
|---|---|---|
| Короткие ответы | Llama 3.2 3B на iGPU | «Что такое радуга?» |
| Текстовый резерв | Llama 3.2 3B на CPU | «Только CPU, дай определение» |
| Тексты, перевод, вычитка | Gemma 4 31B | «Сократи отчёт» |
| Логика и математика | DeepSeek R1 32B | «Докажи теорему» |
| Код, тесты, SVG и работа в проекте | Qwen 3.8 27B | «Запусти тесты», «Создай логотип» |
| Поиск регрессий, ревью изменений в нескольких файлах, проверка патча | Inkling 2 Mini | «Найди регрессию в коде и запусти тесты», «Разбери diff из трёх модулей» |
| Администрирование | GPT-OSS 20B | «Проверь журнал systemd» |
| Файлы и структурированные данные | Mistral Small 3.2 24B | «Создай каталог», «Извлеки поля в CSV» |
| Визуальные промпты и раскадровки | Blackfrost Qwen 3.8 27B | «Составь раскадровку ролика» |
| Облачная разработка | Codex GPT-6.2 Sol | «Codex: предложи патч» |
| Облачная редактура | Claude Haiku 5.5 | «Claude: перепиши письмо» |

У [Inkling 2 Mini](https://thinkingmachines.ai/news/inkling-2-mini/) в этом примере приоритет 88. Для сборки Omarchy `inkling-2-mini-llamacpp` с runtime `llamacpp-inkling2` проверены вызов инструмента и продолжение после его ответа. Инструменты даёт клиент. Размер контекста берётся из установки Omarchy. Если история уже не помещается в другие локальные профили, Inkling может продолжить и короткий диалог. Вход Reactor остаётся текстовым.

## Локальный режим и конфиденциальность

Для задач с личными данными, ключами, кошельками или настройками компьютера начните новый разговор с `Локально:` и используйте локальную модель или AUTO. В API передавайте заголовок `X-Reactor-Local-Only: 1` **в каждом запросе**, особенно если клиент сокращает историю. Наличие заголовка включает ограничение при любом значении.

```bash
curl --noproxy '*' http://127.0.0.1:19480/v1/chat/completions \
  -H 'Content-Type: application/json' \
  -H 'X-Reactor-Local-Only: 1' \
  -d '{"model":"auto","messages":[{"role":"user","content":"Объясни, что такое GGUF"}]}'
```

Reactor проверяет переданную историю, включая результаты инструментов, их описания, выбор функции и формат ответа. Если действует локальное ограничение, JEV пропускается, AUTO выбирает среди локальных моделей, а прямой вызов облачного исполнителя отклоняется с HTTP 403 и кодом `local_only_required`. Ответ локального исполнителя помечается `X-Reactor-Local-Only: 1`. Автоматический фильтр может ошибаться. Не полагайтесь на него как на единственную защиту.

Перед обращением к JEV Reactor создаёт отдельную копию текста и описаний. В ней маскирует распознанные идентификаторы, например URL, до обрезки текста. При повторе фрагмента в том же запросе используется одна и та же замена. Исполнитель получает исходный контекст. Маскирование для JEV не скрывает данные от явно выбранного облачного исполнителя.

## JEV и резервный выбор

Откройте **AUTO → Настроить** и нажмите шестерёнку JEV справа вверху. Без ключа переключатель выключен и недоступен. Введите ключ TypeSafe в скрытое поле под заголовком и нажмите **Сохранить ключ**. Включите JEV отдельным действием. Для замены введите новый ключ и нажмите **Заменить ключ**. После сохранения поле показывает «Ключ сохранен». Ключ хранится в `private/jev.key` с правами `0600`.

В терминале доступны `reactorctl jev-key`, `reactorctl jev-enabled on` и `reactorctl jev-enabled off`. По умолчанию JEV выключен. Переключатель сохраняется в `private/jev-enabled` и действует после перезапуска.

При включённом JEV и отсутствии локального ограничения Reactor применяет общие правила AUTO для всех клиентов, включая Pi, Omarchy, локальные приложения без токена и авторизованные сетевые приложения. Для определения задачи Reactor отправляет [TypeSafe](https://docs.typesafe.ai/api/system-one) до 2048 символов обработанной последней реплики. При нескольких кандидатах он также отправляет их обработанные описания под одноразовыми обозначениями. История, системные сообщения, схемы инструментов и их результаты не передаются селектору. Маскирование чувствительных фрагментов не гарантирует анонимность. Запросы платные. За один запрос JEV определяет тип задачи и рекомендует профиль по описанию. При единственном участнике остаётся только вопрос о задаче. Выбор проверяется по действующим ограничениям перед запуском. Явный ID и продолжение вызова инструмента обходят JEV.

Если нет ключа, JEV занят или закончился баланс, Reactor использует локальные признаки задачи, ключевые слова и приоритет среди совместимых профилей. То же происходит при сетевой ошибке, тайм-ауте в 3 секунды, недопустимом ответе или смене участников во время выбора. При недоступности рекомендованной модели учитывается распознанная задача. При выключенном JEV действуют те же локальные правила для всех клиентов.

После HTTP 402 или отказа в доступе пауза составляет 15 минут, при остальных ошибках — минуту. Следующий подходящий запрос после паузы снова использует JEV. «Снять паузу» разрешает следующую попытку сразу. Само нажатие ничего не отправляет. Заголовок `X-Reactor-Selector` отражает результат выбора, а `X-Reactor-Reason` содержит `jev`, `keyword` или `rank`. `X-Reactor-Intent` сообщает распознанную задачу, `X-Reactor-Task` — применённый тип профиля. У продолжения вызова инструмента `X-Reactor-Origin` сохраняет источник первоначального выбора. Панель показывает решение в строке последнего запроса.

## Выбор модели

`GET /v1/models`, `/local-ai/models.json`, `reactorctl models` и Pi используют единый каталог. Сначала идёт `auto`, затем доступные текстовые профили и локальные генераторы, включая модели для ручного выбора. Облачные профили доступны владельцу.

- `auto` использует только включённые профили с непустым описанием. Учитываются тип задачи, доступная память, инструменты и контекст. Если никто не подходит, сервер возвращает `no_compatible_local_model`. Облачные модели исключены из AUTO до явного разрешения в их карточках.
- Для старых клиентов остаются скрытые имена `default` (выбор панели), `auto-local` (локальные правила) и `auto-jev` (только при включённом JEV). Локальный выбор сохраняется при перезапуске. Если профиль исчез, служба возвращается в `auto`.
- `codex` — отдельный текстовый режим. Для совместимости осталась команда `reactorctl connect`, затем `reactorctl select codex`. Панель позволяет добавить отдельные модели по имени. Для возврата используйте `reactorctl disconnect`. Выбор аккаунта обеспечивает Omarchy, OAuth ведёт Codex App Server. Перезапуск службы отключает облако. Токены из старого Reactor не переносятся. Состояние «подключён» подтверждает тип аккаунта, фактические лимиты проверяются при запросе. Настройки семплирования и точный лимит вывода Chat Completions в адаптере Codex не гарантируются. Внешние инструменты через облако не поддерживаются.
- Явный ID обходит подбор AUTO. Проверки прав и требование локальной обработки сохраняются.

## Подключение локальных приложений

База OpenAI-совместимого интерфейса — `http://127.0.0.1:19480/v1`. Прямые локальные запросы к `GET /v1/models`, `POST /v1/chat/completions` и `POST /v1/responses` (JSON или SSE) работают без заголовка `Authorization`, в том числе при включённой сети. Проверьте каталог командой ниже.

```sh
curl --noproxy '*' http://127.0.0.1:19480/v1/models
```

Любой процесс на компьютере может пользоваться локальными моделями и занимать ресурсы устройства. При включённом JEV локальный процесс также может инициировать платный выбор модели без токена. Для выполнения запроса в облаке нужен ключ владельца. Запросы с Origin, Forwarded, X-Forwarded-For или посторонним Host требуют авторизации. Не проксируйте локальный порт для доступа извне. Ключ владельца `private/api.key` даёт доступ к разрешённым в панели внешним режимам. Pi получает его автоматически. Ранее выданные токены приложений продолжают работать. Если клиент передаёт ключ, Reactor проверяет его и отклоняет неверный.

## Responses API

`POST /v1/responses` использует те же права, модели, AUTO, фильтр конфиденциальности и выбор JEV, что и Chat Completions.

```bash
curl --noproxy '*' http://127.0.0.1:19480/v1/responses \
  -H 'Content-Type: application/json' \
  -H 'X-Reactor-Local-Only: 1' \
  -d '{"model":"auto","input":"Кратко объясни разницу между RAM и VRAM","store":false}'
```

- Принимаются строка `input` или массив текстовых сообщений, `instructions`, `max_output_tokens`, функции и результаты функций. Схемы ответа и параметры генерации зависят от исполнителя.
- Для обычного ответа читайте `output`. Текст находится в частях типа `output_text`. При `stream: true` клиент получает именованные события SSE, включая `response.output_text.delta` и события аргументов функций. Проверяйте итоговый статус.
- Для продолжения передайте историю и элементы `function_call` и `function_call_output` с тем же `call_id`. Продолжение привязано к исполнителю и области доступа. Саму функцию выполняет клиент.
- Поддерживается подмножество Responses без серверной истории. Опустите `store` или задайте `false`. Сохранение диалогов, `previous_response_id`, фоновое выполнение, встроенные инструменты OpenAI, нетекстовые вложения и WebSocket не поддерживаются. Совместимость каждого конкретного клиента нужно проверять отдельно.

## Локальные медиамодели

После установки движков и обнаружения полных комплектов весов профили появляются в **Управлении моделями**, Pi и API. Их можно выбрать по ID или использовать через AUTO. В карточке меняются описание, приоритет, ключевые слова и участие в AUTO. Отключение профиля сохраняет настройки и файлы.

| ID | Задача AUTO | Пример |
|---|---|---|
| `sdxl-base-1.0` | Иллюстрации, портреты и пейзажи | Нарисуй акварельный пейзаж |
| `sdxl-turbo` | Быстрые эскизы и черновики | Нарисуй эскиз башни |
| `flux.1-schnell` | Постеры, баннеры и сложные композиции | Создай постер о космосе |
| `wan2.2-ti2v-5b` | Короткое видео по тексту | Сгенерируй видео с маяком на рассвете |
| `svd-xt` | Анимация готового кадра | Оживи кадр и укажи имя PNG, который вернул Reactor |

Для SVD-XT передайте в последней реплике имя PNG из предыдущего результата Reactor, например `Оживи 0123456789abcdef0123456789abcdef.png`. Произвольные файлы клиента и ссылки из интернета не загружаются. В обычном запросе на генерацию движок получает текст последней реплики. Для описания результата используйте язык, который понимает выбранная модель.

Результат — PNG или MP4. Для локального клиента и владельца в тексте ответа указан путь на сервере. Для сетевого клиента возвращается путь API. В обоих случаях заголовок `X-Reactor-Artifact` содержит маршрут `GET /v1/media/{имя}`. Скачивайте файл через тот же endpoint с теми же правами. Служба помнит последние 1024 ссылки до перезапуска. Сами файлы остаются в `$XDG_DATA_HOME/omarchy-reactor-ai-router/media` (по умолчанию `~/.local/share/omarchy-reactor-ai-router/media`). Следите за свободным местом. Поток медиаответа начинается после завершения генерации.

### Подготовка движков

В нативном режиме для изображений установите совместимый [stable-diffusion.cpp](https://github.com/leejet/stable-diffusion.cpp) с поддержкой `--prompt-file` и `--disable-image-metadata`. В каталоге данных или корне ручной установки создайте каталог `runtime/bin` и поместите в него ссылку `sd-cli` на доверенный исполняемый файл. Сохраните рядом с оригиналом нужные ему библиотеки. Для видео нужны FFmpeg с libx264 и изолированное окружение Diffusers. Пример для ROCm 7.2 с uv рассчитан на ручную установку. Для версии из каталога выполняйте его из каталога данных и укажите полный путь к requirements-video.txt из репозитория. Для другого ускорителя выберите [подходящую сборку PyTorch](https://pytorch.org/get-started/previous-versions/).

```bash
uv python install --no-bin --install-dir "$PWD/runtime/python" 3.12
UV_PYTHON_INSTALL_DIR="$PWD/runtime/python" uv venv --managed-python --python 3.12 runtime/media-venv
uv pip install --python runtime/media-venv/bin/python torch==2.11.0 torchvision==0.26.0 --index-url https://download.pytorch.org/whl/rocm7.2
uv pip install --python runtime/media-venv/bin/python -r requirements-video.txt
runtime/media-venv/bin/python -I -c 'from diffusers import StableVideoDiffusionPipeline, WanPipeline, AutoencoderKLWan' && touch runtime/media-venv/ready
```

Используйте только доверенные веса. Поддерживаемые имена и структура каталогов определены в [media.py](src/reactor/media.py). Сканируются рабочая папка, каталог `weights`, `~/.models`, `~/.lmstudio/models` и `~/Projects/sd.cpp/models`. Можно создать симлинки вместо копирования.

- SDXL — файл `sd_xl_base_1.0.safetensors` или `sd_xl_turbo_1.0_fp16.safetensors`.
- FLUX — папка `flux1-schnell` с `flux1-schnell-Q4_K_S.gguf`, `clip_l.safetensors`, `t5xxl_fp16.safetensors` и `ae.safetensors`.
- Для видео нужны локальные каталоги Diffusers с индексами, конфигурациями и всеми частями весов. Поддерживаются [Wan](https://huggingface.co/Wan-AI/Wan2.2-TI2V-5B-Diffusers) в `Wan2.2-TI2V-5B-Diffusers` или `Wan-AI/Wan2.2-TI2V-5B-Diffusers/<ревизия>` и [SVD-XT](https://huggingface.co/stabilityai/stable-video-diffusion-img2vid-xt) в `svd-xt-diffusers` с вариантом fp16.

После установки перезапустите службу и обновите каталог Pi. Движки стартуют для каждого запроса отдельно. Дополнительные веса автоматически не скачиваются.

## Внешние клиенты

Только в профиле установки **Network** можно выбрать, как подключатся другие устройства. Сразу после перехода на Network действует режим **Local** (`127.0.0.1:19480`). Старые настройки сети не открывают порт. Для удалённого клиента выберите один вариант:

- **VPN-only** — до 16 подтверждённых пар «интерфейс и IPv4- или IPv6-адрес» одновременно. Выберите пары из `reactorctl network-info`. Команда `reactorctl network-add vpn:<name>:<ip>` добавляет одну пару из Local или VPN-only, а `reactorctl network-remove vpn:<name>:<ip>` удаляет только её. При потере пары остальные продолжают работать. После удаления или потери последней пары остаётся Local. Новые и вернувшиеся адреса нужно добавить явно.
- **HTTPS (Proxy)** — администратор настраивает nginx или Caddy и сертификаты на том же узле. Прокси завершает TLS и направляет `/v1/` на `127.0.0.1:19482`. Не используйте для этого локальный API `19480`. Proxy и VPN-only нельзя совмещать.

Если UFW уже включён и его файлы доступны для чтения, в **VPN → Настройки** видно состояние [сохранённого правила UFW](docs/REMOTE_ACCESS.md#правило-ufw-для-vpn). Обновление сведений (`firewall-info`) не требует повышения прав и не проверяет ядро. Действия **Добавить правило** и **Удалить правило** относятся к одной активной паре «VPN-интерфейс + IPv4-адрес». Правило разрешает TCP из всей напрямую подключённой частной подсети через этот интерфейс на выбранный адрес и порт API.

Reactor разрешает изменения только для простых совместимых конфигураций на проверенной сборке Arch UFW 0.36.2 с фиксированными контрольными суммами SHA-256, системным Python 3.14 и `iptables-nft`. После подтверждения в панели и разрешения Polkit Reactor берёт штатную блокировку UFW и заново проверяет VPN, слушающий сокет, сохранённые и действующие правила. Через `iptables` он меняет одно правило IPv4 в ядре, затем атомарно заменяет `user.rules`, изменив только эту запись. UFW не перезагружается, правила IPv6 не меняются.

Не меняйте правила параллельно. **Ошибка не означает откат.** После добавления ядро уже может пропускать трафик (`live-only`), а после удаления доступ может вернуться из-за записи в файле (`saved-only`). В **VPN → Настройки** нажмите [Проверить обе стороны](docs/REMOTE_ACCESS.md#сбой-изменения-ufw) через Polkit (`firewall-check`). Если Reactor подтвердил прерванную операцию и она по-прежнему нужна, выберите **Завершить добавление** или **Завершить удаление** и снова подтвердите в панели и Polkit. Изменится только файл. Иначе обратитесь к администратору, не повторяйте операцию.

Статус **Правило сохранено** не подтверждает доступ с другого устройства. Если правило больше не нужно, **удалите его до отключения VPN, смены режима или удаления Reactor**. Эти действия не удаляют правило. Не открывайте доступ заново ради очистки.

`reactorctl network-on vpn:<name>:<ip>` заменяет весь выбор. Чтобы временно закрыть удалённый доступ, выберите **Локально → Отключить сетевой доступ** или выполните `reactorctl network-off`. Профиль Network и Helper останутся. Чтобы перейти на профиль **Local**, выполните `check --local` и `install --local` из [раздела установки](#installation). Установщик снимет сетевые привязки и с подтверждением Polkit удалит только свой Helper. При следующем переходе на Network доступ придётся настроить заново.

Физические устройства учитываются в общем числе интерфейсов, но прямой доступ по LAN и привязка ко всем адресам запрещены. Для подтверждения ZeroTier нужен [systemd Helper](docs/REMOTE_ACCESS.md#linux-systemd-helper), для проверки нативного WireGuard — нет. Reactor работает без прав root.

**ZeroTier.** В Linux служба ZeroTier может работать от отдельного пользователя `zerotier-one`. При сбое прямого вызова CLI Helper может использовать [сокет `reactor-zt-status.socket` только для root](docs/REMOTE_ACCESS.md#если-интерфейса-нет-в-списке). Отказ сети в ответе CLI не перепроверяется через сокет. Режим моста не поддерживается. Reactor предлагает только подтверждённые устройства. Не копируйте токен ZeroTier и не меняйте права доступа к его файлу.

**Tailscale (TUN) и NetBird (Userspace).** Одного статуса CLI недостаточно ни с Helper, ни без него. На локальном Unix-сокете провайдера должен отвечать демон с UID 0. Имя интерфейса должно совпадать с указанным в `/proc` для дескриптора TUN этого демона. Эта проверка не касается нативного WireGuard и TAP ZeroTier.

Изолированный Helper работает без capabilities, поэтому Linux может запретить ему читать данные более привилегированного демона в `/proc`. Статус `ready` подтверждает получение корректного снимка, а не проверку TUN. Reactor не предлагает неподтверждённые пары и закрывает доступ по ним. Не расширяйте права Helper и не ослабляйте изоляцию.

Reactor периодически проверяет локальное состояние, а не доступность удалённого узла. Возраст снимка Helper может достигать 4 секунд, поэтому потеря IP не всегда видна сразу.

Для всех сетевых адресов действует один общий Bearer-токен. Он нужен даже для запроса каталога. На активной вкладке **VPN** или **Reverse Proxy** откройте **Настройки** и нажмите **Копировать** рядом с токеном. После `reactorctl network-rotate` обновите токен у всех удалённых клиентов. Он разрешает только локальных исполнителей. На AUTO действует общий переключатель JEV. Управление остаётся на Unix-сокете.

[Команды, установка и отключение Helper, примеры nginx и Caddy, сертификаты и проверка двух VPN-сетей](docs/REMOTE_ACCESS.md)

Для Omarchy есть отдельный ключ `private/pair.key`. Только на локальном API `127.0.0.1:19480` доступны каталог `/local-ai/models.json` и Chat по пути `/local-ai/{recipe}/v1/chat/completions`. Ключ сопряжения допускает только локальные модели. Его нельзя использовать для административного IPC или облака. Сетевой API `19482` не публикует `/local-ai/`: настройка HTTPS по этой инструкции не включает `omarchy models pair`. Не пробрасывайте локальный порт. В локальной установке Pi запускается с временным расширением через `reactorctl chat` или `reactorctl agent`. Глобальные настройки провайдеров Pi не перезаписываются.

## Размещение и обслуживание

| Путь | Назначение |
|---|---|
| `src/reactor/` | Служба на Python 3.11+, aiohttp, PyYAML, политика, локальный и облачный адаптеры |
| `plugin/` | Плагин QML с английским и русским каталогами, ID `alexbic.reactor-ai-router` |
| `private/` | Локальные настройки, ключи, список загрузок и правила AUTO. Не публиковать. |
| `runtime/bin/` | Возможное место для llama-swap и llama-server. Пути задаются в конфигурации. |
| `ops/` | Юнит systemd, установщик панели, импорт описаний и инструкция по миграции |
| `tests/` | Автотесты, проверка интерфейса и отдельные интеграционные сценарии |

Таймер простоя llama-swap по умолчанию равен 180 секундам, параметр `ttl` задаётся в секундах. Reactor сопоставляет идентификатор чипа и описание устройства из вывода движка. Если топология изменилась, дождитесь завершения активных запросов и перезапустите службу.

```bash
systemctl --user status omarchy-reactor-ai-router.service
journalctl --user -u omarchy-reactor-ai-router.service -n 30
systemctl --user restart omarchy-reactor-ai-router.service
```

Временные файлы службы живут в `$XDG_RUNTIME_DIR/omarchy-reactor-ai-router`. Изолированный управляющий сокет доступен только пользователю. Все приложения данного пользователя входят в одну область доверия. Служба локального доступа не предназначена для нескольких независимых клиентов с разными правами. При установке из каталога по умолчанию используется `loader=omarchy`, с `--native` — `loader=native`. Дополнительные модели Omarchy можно подключать одновременно с каталогом llama-swap. Запуск выполняется штатной командой `omarchy-local-ai start` в отдельной пользовательской задаче systemd. Пока идёт запрос, `omarchy-local-ai hold` удерживает модель. При нехватке видеопамяти Reactor ищет простаивающую модель на том же устройстве. Встроенные профили переключаются группами llama-swap. Для перехода между llama-swap и Omarchy нужна однозначная привязка к дискретной карте и измеримый объём памяти. Reactor учитывает только подключённые профили. Для Omarchy он проверяет активные запросы, удержания, сетевых клиентов и использует адресную команду `omarchy-local-ai stop --unless-used <id>`. В обратном направлении выгружается конкретная модель через API llama-swap. Освобождение памяти проверяется до запуска. Процессы сторонних приложений принудительно не завершаются.

Reactor определяет задачу и выбирает исполнителя на сервере. При одинаковых правах, доступных моделях, контексте и решении JEV выбор не зависит от интерфейса и названий инструментов записи. Обычный запрос логотипа обрабатывается как векторная графика и код. Явная просьба сохранить файл предполагает использование инструментов. Если выбранный профиль и клиент поддерживают функции, модель может запросить запись файла у клиента. Иначе она возвращает SVG в ответе. Сам Reactor не запускает команды клиента. Обязательный вызов функции сохраняется, а результаты текущего вызова получает тот же исполнитель. Завершённые вызовы не ограничивают следующую задачу и не передаются облачному исполнителю. Для генерации изображения или видео AUTO сначала проверяет подходящие локальные медиапрофили. Обязательный вызов клиентского инструмента сохраняет приоритет. Если нужного профиля нет, Reactor может использовать функцию клиента `generate_image` или `generate_video`. Если нет и такой возможности, текстовая модель готовит промпт или раскадровку с явной пометкой. Просьба написать промпт сама по себе не запускает генератор. Отдельного маршрута `/v1/images/generations` нет.

## Проверки и ограничения

Из корня проекта с установленными зависимостями выполните модульные тесты Python и проверку интерфейса через Node.js. Для проверки панели нужна Omarchy.

```bash
cd ~/Projects/omarchy-reactor-ai-router
PYTHONPATH=src .venv/bin/python -m unittest discover -s tests
node tests/view.mjs
python3 -B ops/agents_panel.py check
```

После установки команда `reactorctl check-pi` проверяет интеграцию с Pi. Сценарий `tests/live.py` запускает реальные модели и рассчитан на определённый набор профилей. Он передаёт `X-Reactor-Local-Only: 1` при каждой генерации и проверяет этот заголовок в ответе. Перед запуском сверьте ожидаемые ID и правила AUTO, затем отключите облачных исполнителей. [Проверки удалённого доступа](docs/REMOTE_ACCESS.md#проверка-на-стенде) рассчитаны на изолированный стенд.

Управление выполняется через Omarchy Agents. Встроенного веб-интерфейса и сервера mTLS нет. Возможности инструментов зависят от клиента и модели.

[Обновление, откат и удаление Reactor](ops/ROLLBACK.md)
