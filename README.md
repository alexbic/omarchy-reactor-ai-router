# Reactor AI Router

Choose a model in Pi or send requests to one local API. Reactor adds a settings panel to **Omarchy Agents** with live memory usage, model filters and editable AUTO routing rules. It runs as a user service and adds no tray icon. English and Russian UI.

![Reactor in Omarchy with GPU, iGPU, CPU and model selection](preview.png)

[See the AUTO settings](docs/auto.png) · [Русское руководство](#руководство-на-русском) · [MIT license](LICENSE)

Both screenshots show the QML interface with sample devices and models. No model weights, accounts or inference engines are bundled.

## Requirements

- Omarchy Quattro with the stock Agents panel, Quickshell and user systemd. The installer checks the installed Agents source before integration. A different panel revision or local edits can block setup.
- Python 3.11+ with venv and pip, Git, Pi (`pi` on PATH), and the standard Omarchy utilities including `jq` and `wl-copy`. [Python packages](requirements.txt) are installed in a separate environment. If the built-in Agents files are missing, the panel installer can request a reinstall of the Omarchy package through pacman.
- For local text inference, install a compatible model with Omarchy Local AI or use native mode with your own `llama-server` and `llama-swap`. Empty installations can open settings but cannot generate text with AUTO until a compatible local profile participates.
- Optional services include supported Omarchy Agents providers, TypeSafe JEV for routing and Hugging Face for discovery and downloads. Native image and video models need compatible weights, stable-diffusion.cpp for images, or PyTorch, [Diffusers dependencies](requirements-video.txt) and FFmpeg with libx264 for video. Third-party software and weights retain their own licenses.

## Installation

**Manual setup required.** Review the code before enabling it. Run as your desktop user inside an unlocked Omarchy session. Keep existing manual installations on their current update path. The marketplace and manual installations share a plugin ID, command and service name.

```bash
omarchy plugin add https://github.com/alexbic/omarchy-reactor-ai-router.git
cd ~/.config/omarchy/plugins/alexbic.reactor-ai-router
python3 -B ops/marketplace.py check
```

Choose **one** command for the first installation.

```bash
# Use installed Omarchy Local AI text models and their own runtimes
python3 -B ops/marketplace.py install

# Alternatively, manage GGUF files and optional media engines directly
python3 -B ops/marketplace.py install --native
```

Native mode accepts `--server /absolute/path/to/llama-server --swap /absolute/path/to/llama-swap`. Choose models in **Manage models**. Newly linked GGUF files start in manual mode. Enable AUTO in each model's settings and describe its job. In the default Omarchy mode installed text recipes start with editable generic AUTO descriptions. Large models still need to fit in memory.

Running `install` creates a private data directory, two local keys, a user systemd unit and a `~/.local/bin/reactorctl` link. It starts the service, enables the panel, creates or updates a user clone of Agents, enables that clone and may restart the shell. This changes the active Agents widget. It leaves system QML intact. Existing unrelated launchers, units and unrecognized edits to managed panel files stop installation. Back up a customized Agents clone before proceeding.

Open **Omarchy Agents → Reactor**. Choose the gear for settings or the terminal for Pi. Verify with `~/.local/bin/reactorctl models`. Local endpoints include `GET /v1/models`, `POST /v1/chat/completions` and stateless `POST /v1/responses` at `http://127.0.0.1:19480`.

### Hardware and providers

The dashboard reads CPU, DRM and available NVIDIA memory counters. Omarchy Local AI controls its own device placement. Native mode discovers CUDA, ROCm and Vulkan backends at pool startup. New GGUF links prefer a matched dedicated GPU, then integrated graphics, then CPU. Missing drivers or ambiguous cards can leave only CPU available. Restart after hardware changes. Manual `devices` rules override discovery. Memory estimates and GPU labels depend on the driver.

**Manage models → Cloud** lists supported providers detected through Agents. Codex and Claude Code need their respective signed-in CLIs. OpenRouter, DeepSeek, Fireworks, MiniMax, ZAI and Synthetic use compatible OpenCode and Pi integrations. A provider's presence in Agents alone does not guarantee a usable model catalog. Enable a model explicitly for owner use. Cloud grants pause on service restart. Reconnect from the panel. Cloud AUTO requires an explicit directive such as `Cloud: summarize this` and a participating model.

Local apps on this machine can use the loopback API without a token. Remote access, cloud inference and JEV start off. Enabling JEV can send a filtered request excerpt and model descriptions to TypeSafe, including for loopback callers. Cloud executors can receive the conversation. Use `X-Reactor-Local-Only: 1` from the first request for local processing. Network access uses a separate token and plain HTTP. Keep it on a trusted network. Review the provider, download and privacy sections below before enabling optional services.

### Migrating the pre-release ID

The plugin ID is now `alexbic.reactor-ai-router`. For a manual installation under `~/Projects`, follow the [native update steps](ops/ROLLBACK.md#обновление-нативной-установки). The installer backs up the recognized old panel and updates the settings shortcut. If you installed the pre-release **Git checkout** under `io.github.alexbic.reactor-ai-router`, use its removal instructions before updating it, then add the new ID using the installation steps above. Preserve the external data directory. Do not install both IDs. The service name, API routes and Agents provider ID stay the same.

### Updates

```bash
omarchy plugin update alexbic.reactor-ai-router
cd ~/.config/omarchy/plugins/alexbic.reactor-ai-router
python3 -B ops/marketplace.py check
python3 -B ops/marketplace.py install
```

Existing setup files and loader choice are preserved. Marketplace paths for `private/`, `runtime/` and `.venv/` below are relative to `~/.local/share/omarchy-reactor-ai-router/`. Keep runtime binaries and symlinks outside the plugin checkout. The manual developer installation instead stores those directories beside the source.

## Removal

Stop model requests and downloads first. If the installer created your Agents clone, disable it to restore the built-in panel. If the clone existed before setup, restore your backed-up version. Keep customizations you want before removing any clone.

```bash
cd ~/.config/omarchy/plugins/alexbic.reactor-ai-router
python3 -B ops/marketplace.py remove
omarchy plugin disable "$USER.agents"
omarchy plugin enable omarchy.agents
cd ~
omarchy plugin remove alexbic.reactor-ai-router
```

The removal helper stops and disables the matching service and removes its unit and matching command and icon links. The disabled Agents clone, private data, keys, generated media, downloaded weights and model links remain on disk. Review them locally before deleting anything. Never remove a shared model directory or another plugin's files.

## Руководство на русском

Reactor 0.10.0 добавляет в **Omarchy Agents** управление моделями и единый локальный API для Pi и других клиентов. Выберите модель вручную или доверьте выбор AUTO. Проект распространяется по [лицензии MIT](LICENSE).

Для новой установки из каталога выполните [установку](#installation). После `omarchy plugin add` нужен отдельный запуск установщика. По умолчанию Reactor использует текстовые модели Omarchy Local AI. Для GGUF, поиска открытых весов и локальных генераторов при первой установке выберите `install --native`. В этом режиме `autoDevices` при пустом `devices` подбирает правила при запуске пула, без перезаписи настроек на диске. В интерфейсе показываются также устройства, для которых у движка нет подходящего драйвера.

При установке из каталога пути `private/`, `.venv/` и `runtime/` отсчитываются от `~/.local/share/omarchy-reactor-ai-router/`. При ручной установке они отсчитываются от корня проекта. Не совмещайте два варианта. Для удаления версии из каталога см. [Removal](#removal).

- [Подготовка службы](#подготовка-службы) и [установка панели](#установка-и-обновление-интерфейса)
- [Управление моделями](#управление-моделями), [поиск GGUF](#поиск-на-hugging-face) и [медиамодели](#локальные-медиамодели)
- [Локальный режим](#локальный-режим-и-конфиденциальность), [JEV](#jev-и-резервный-выбор) и [выбор модели](#выбор-модели)
- [API для приложений](#подключение-локальных-приложений), [Responses API](#responses-api) и [переход с Docker](ops/ROLLBACK.md)

## Подготовка службы

Этот раздел предназначен для отдельной ручной установки из исходников. Для установки из каталога он не нужен.

Если служба уже настроена, см. [обновление нативной установки](ops/ROLLBACK.md). Для первой установки понадобятся Omarchy с Agents, Pi, Python 3.11 или новее с venv и pip, а для нативного пула — совместимые исполняемые файлы `llama-server` и `llama-swap`. Установщик панели не устанавливает движки и не создаёт конфигурацию службы.

Для новой установки используйте каталог из [пользовательского юнита systemd](ops/omarchy-reactor-ai-router.service).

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

Создайте `private/config.json` по [примеру для CPU](examples/config.cpu.json). Замените пути к обоим движкам и каталогу весов. Поле `file` задаёт путь к существующему GGUF относительно `weights`. Для первой проверки выберите модель, которая помещается в оперативную память. В примере один участник AUTO с контекстом 8192 токена и без инструментов. Для GPU дополнительно нужны правила сопоставления в `devices`.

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

После подготовки файлов установите юнит и проверьте каталог. При другом расположении проекта сначала измените пути в копии юнита.

```bash
install -m 644 ops/omarchy-reactor-ai-router.service ~/.config/systemd/user/
systemctl --user daemon-reload
systemctl --user enable --now omarchy-reactor-ai-router.service
reactorctl models
```

Если виден только `auto`, проверьте наличие файла модели и выбранное устройство. Когда появится профиль, переходите к установке панели.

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

Выполните из корня проекта в разблокированном сеансе Omarchy. Требуются установленный Pi, работающая служба Reactor и исполняемый файл `~/.local/bin/reactorctl`. Команда `check` проверяет совместимость без изменений. Для установки обеих частей интерфейса достаточно одной команды `install`.

```bash
python3 ops/agents_panel.py check
python3 ops/agents_panel.py install
```

Установщик включает панель настроек, создаёт или обновляет пользовательскую копию Agents через механизм `omarchy plugin clone` и возвращает скрытую строку Reactor. При миграции он сохраняет прежний виджет в `~/.config/omarchy/reactor-backup-*/`. При изменении кода интерфейса установщик перезапускает оболочку. Если Agents выключен, копия занимает место на панели автоматически. Если файлов встроенного Agents нет, установщик запрашивает установку или восстановление пакета `omarchy` через pacman. Копирование одной папки `plugin/` не подключает действия в Agents.

В Omarchy Agents монохромный значок Reactor занимает ту же ячейку, что и у соседних агентов. Цвет меняется вместе с фоном панели по тем же правилам, что у Codex и Local AI. В настройках значок принимает цвет заголовка. Все три SVG находятся в `plugin/assets/`. Установщик регистрирует основной и монохромный значки для окна Pi в `$XDG_DATA_HOME/icons/hicolor/scalable/apps/` (по умолчанию `~/.local/share/icons/hicolor/scalable/apps/`) под именами `org.omarchy.reactor` и `org.omarchy.reactor-symbolic`.

Пользовательская копия `~/.config/omarchy/plugins/$USER.agents` сохраняется при обновлениях системы. Для возврата к системной панели выполните `omarchy plugin disable "$USER.agents"`. Копия останется на диске. Системная панель показывает статус Reactor без наших кнопок. При изменениях исходного кода Omarchy снова выполните `check` перед обновлением. Установщик останавливается при неизвестных изменениях в заменяемых файлах.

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

Нажмите на адрес API, чтобы его скопировать. Значок слева переключает локальный и сетевой режимы. При включении сетевого доступа справа в строке адреса появляется стрелка выбора IP, а ниже — маска токена, глаз и кнопки копирования и замены.

В разделе **cURL** выберите список моделей (GET) или запрос к чату (POST). Для чата задайте локальную модель или AUTO, текст и при необходимости включите потоковый ответ SSE. Выбор влияет только на пример. Кнопка **Скопировать команду** помещает команду в буфер, запуск происходит в вашем терминале. Локальная команда работает без токена. Для сетевого адреса задайте на клиенте переменную окружения `REACTOR_TOKEN` с сетевым токеном. В самой команде нет значений ключей. Текст запроса входит в команду и может сохраниться в истории терминала.

Первая строка списка **AUTO** показывает количество участников и общее число профилей. Нажмите на название, чтобы выбрать автоматический режим. В разделе **Настроить** видны только модели с включённым AUTO. Кнопка с приоритетом открывает правила модели.

После включения модели в разделе **Управление моделями** старые фильтры сбрасываются, а модель появляется сразу под **AUTO**. Для поиска можно ввести имя файла без расширения или ID. В подсказке локальной модели указан размер основного файла весов, если он известен. У импортированных моделей там же виден ID для API. Новые модели доступны для ручного выбора, участие в AUTO включается отдельно.

В общем списке нажатие на название модели выбирает её вручную. Кнопка **AUTO 83 ›** или **Вручную ›** справа открывает редактор. Включите компактный переключатель **AUTO** справа от названия модели, чтобы открыть описание для JEV и правила выбора. Заполните описание, выберите типы задач и сохраните. Счётчик над описанием показывает длину сохраняемого текста. Когда остаётся 32 символа или меньше, счётчик и рамка меняют цвет. При 320 символах описание можно сохранить. При превышении лимита редактор показывает, сколько символов нужно убрать, и сохраняет весь черновик в поле до исправления. Выключение AUTO сохраняет прежние правила и описание для повторного включения. Можно настроить приоритет от 0 до 100 и ключевые слова через запятую. Сброс возвращает значения из конфигурации профиля. Правки хранятся в `private/auto.json`.

Описания видны в списке AUTO и в редакторе при включённом AUTO. Для переноса из llama-swap запустите `.venv/bin/python ops/import_descriptions.py /путь/к/config.yaml`. Проверьте список и добавьте `--apply` для записи. Импорт читает только поле `models.<id>.description` у совпавших ID, сохраняет флаги ручного выбора и пропускает отредактированные профили. После импорта перезапустите службу при отсутствии активных запросов.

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

По умолчанию работает только локальный API, нажатие на URL копирует адрес. Значок слева включает сетевой порт `19482` (параметр `networkPort`) на последнем выбранном IP. Повторное нажатие закрывает порт и запоминает IP в `private/network.json`. Если адрес ещё не сохранён, действует `0.0.0.0` на всех IPv4-интерфейсах, включая VPN и виртуальные сети.

Только в сетевом режиме справа в строке URL появляется стрелка. Список содержит `0.0.0.0` и IPv4-адреса физических проводных интерфейсов и bond. Фильтр списка не ограничивает доступ при привязке ко всем интерфейсам. Вариант **Ввести IPv4 вручную** позволяет указать другой адрес этого компьютера. Enter применяет адрес, Esc отменяет ввод. Если сохранённый IP недоступен, порт остаётся закрытым до выбора доступного IP.

В режиме `0.0.0.0` при копировании Reactor подставляет первый доступный IP Ethernet или bond. Наведите курсор на URL, чтобы увидеть адрес для клиента.

При первом включении сети Reactor создаёт токен. Глаз показывает его на 15 секунд, повторное нажатие сразу скрывает. **Копировать** передаёт токен через stdin в `wl-copy --sensitive`. **Пересоздать** требует подтверждения и блокирует старый токен для новых запросов. Статус содержит только последние шесть символов. Клиент передаёт токен в заголовке `Authorization: Bearer <токен>`. На сетевом порту этот токен обязателен даже при обращении с того же компьютера. Сетевой токен разрешает только локальных исполнителей. На выбор в AUTO распространяется общий переключатель JEV. Управление службой остаётся на Unix-сокете.

**HTTP не шифрует запросы и токен.** Используйте защищённый VPN с привязкой к его IP или TLS-прокси. Не публикуйте HTTP-порт в интернете. См. [защиту Bearer-токенов в RFC 6750](https://www.rfc-editor.org/rfc/rfc6750#section-5.2). Reactor не меняет межсетевой экран и проброс портов.

Для Omarchy есть отдельный ключ `private/pair.key`, каталог `/local-ai/models.json` и Chat по пути `/local-ai/{recipe}/v1/chat/completions`. Этот ключ допускает только локальные модели. Его нельзя использовать для административного IPC или облака. Включение стандартного `omarchy models pair` требует отдельно согласованного DNS-имени и доверенного HTTPS на 443. В локальной установке Pi запускается с временным расширением через `reactorctl chat` или `reactorctl agent`. Глобальные настройки провайдеров Pi не перезаписываются.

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

Временные файлы службы живут в `$XDG_RUNTIME_DIR/omarchy-reactor-ai-router`. Изолированный управляющий сокет доступен только пользователю. Все приложения данного пользователя входят в одну область доверия. Служба локального доступа не предназначена для нескольких независимых клиентов с разными правами. По умолчанию используется `loader=native`. Дополнительные модели Omarchy можно подключать одновременно с каталогом llama-swap. Запуск выполняется штатной командой `omarchy-local-ai start` в отдельной пользовательской задаче systemd. Пока идёт запрос, `omarchy-local-ai hold` удерживает модель. При нехватке видеопамяти Reactor ищет простаивающую модель на том же устройстве. Встроенные профили переключаются группами llama-swap. Для перехода между llama-swap и Omarchy нужна однозначная привязка к дискретной карте и измеримый объём памяти. Reactor учитывает только подключённые профили. Для Omarchy он проверяет активные запросы, удержания, сетевых клиентов и использует адресную команду `omarchy-local-ai stop --unless-used <id>`. В обратном направлении выгружается конкретная модель через API llama-swap. Освобождение памяти проверяется до запуска. Процессы сторонних приложений принудительно не завершаются.

Reactor определяет задачу и выбирает исполнителя на сервере. При одинаковых правах, доступных моделях, контексте и решении JEV выбор не зависит от интерфейса и названий инструментов записи. Обычный запрос логотипа обрабатывается как векторная графика и код. Явная просьба сохранить файл предполагает использование инструментов. Если выбранный профиль и клиент поддерживают функции, модель может запросить запись файла у клиента. Иначе она возвращает SVG в ответе. Сам Reactor не запускает команды клиента. Обязательный вызов функции сохраняется, а результаты текущего вызова получает тот же исполнитель. Завершённые вызовы не ограничивают следующую задачу и не передаются облачному исполнителю. Для генерации изображения или видео AUTO сначала проверяет подходящие локальные медиапрофили. Обязательный вызов клиентского инструмента сохраняет приоритет. Если нужного профиля нет, Reactor может использовать функцию клиента `generate_image` или `generate_video`. Если нет и такой возможности, текстовая модель готовит промпт или раскадровку с явной пометкой. Просьба написать промпт сама по себе не запускает генератор. Отдельного маршрута `/v1/images/generations` нет.

## Проверки и ограничения

Из корня проекта с установленными зависимостями выполните модульные тесты Python и проверку интерфейса через Node.js. Для проверки панели нужна Omarchy.

```bash
cd ~/Projects/omarchy-reactor-ai-router
PYTHONPATH=src .venv/bin/python -m unittest discover -s tests
node tests/view.mjs
python3 ops/agents_panel.py check
```

После установки команда `reactorctl check-pi` проверяет интеграцию с Pi. Сценарий `tests/live.py` запускает реальные модели и рассчитан на определённый набор профилей. Он передаёт `X-Reactor-Local-Only: 1` при каждой генерации и проверяет этот заголовок в ответе. Перед запуском сверьте ожидаемые ID и правила AUTO, затем отключите облачных исполнителей. Для `tests/live_network.py` требуется отдельное сетевое пространство имён, указанное в начале файла.

Управление выполняется через Omarchy Agents. Встроенного веб-интерфейса и сервера mTLS нет. Возможности инструментов зависят от клиента и модели.

[Переход с Docker и восстановление нативной установки](ops/ROLLBACK.md)
