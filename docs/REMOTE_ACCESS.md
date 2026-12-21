# Удалённый доступ к Reactor

[English summary](#english-summary) · [VPN-only](#vpn-only) · [Helper](#linux-systemd-helper) · [HTTPS](#https) · [Проверка на стенде](#проверка-на-стенде)

## Профиль установки и режим доступа

**Local** подходит, если все клиенты работают на этом компьютере. Reactor принимает запросы на loopback, позволяет копировать адрес API и примеры cURL. Он не устанавливает Helper, не сканирует сетевые интерфейсы и не предлагает настройки VPN, Proxy или управление удалённым API.

**Network** добавляет системный Helper и выбор режима доступа. При переходе на Network сетевой порт остаётся закрытым. Можно оставить режим **Local**, выбрать **VPN-only** с одним или несколькими адресами либо **HTTPS (Proxy)**. VPN-only и HTTPS нельзя включить одновременно.

Профиль определяет, **можно ли настроить входящий доступ с других устройств**, а не список разрешённых клиентов. Состав клиентов ограничивайте правилами VPN, прокси и межсетевого экрана. Выбор локальных и облачных исполнителей, загрузчик `--native`, JEV и правила AUTO от профиля не зависят. Выбор адреса не меняет права клиента.

### Как выбрать профиль

**При обновлении с открытым LAN-адресом или `0.0.0.0`** сначала [закройте прежний доступ и проверьте фактический порт](../ops/ROLLBACK.md#legacy-lan). Обновление исходников и `check` не останавливают старую службу. При отказе установки повторите проверку порта, не полагайтесь на новую панель.

Встроенная панель Omarchy Agents должна быть установлена заранее. Если её файлов нет, установщик Reactor остановится до внесения изменений. Используйте установщик только из доверенного источника: контрольные суммы SHA-256 в окне Polkit проверяют целостность файлов, но не удостоверяют личность автора.

После [добавления плагина в Omarchy](../README.md#installation) выполняйте команды от обычного пользователя в `~/.config/omarchy/plugins/alexbic.reactor-ai-router`. У `check` и `install` флаги `--local` и `--network` взаимоисключающие. `check` ничего не меняет. Без флага первая установка и обновление старой версии без профиля выбирают Local. При [обновлении](../README.md#updates) без флага сохраняется выбранный профиль. В Network потребуется Polkit; ранее открытые адреса могут восстановиться. Загрузчик `--native` выбирают при создании конфигурации, а не при смене профиля.

Если ваша версия установщика не распознаёт эти флаги, остановитесь. Не запускайте установщик от root и не обходите проверку ручным копированием Helper.

Для сетевых настроек:

```sh
cd ~/.config/omarchy/plugins/alexbic.reactor-ai-router
python3 -B ops/marketplace.py check --network
python3 -B ops/marketplace.py install --network
```

Подтвердите установку [Helper](#linux-systemd-helper) в системном диалоге Polkit. Установщик не создаёт VPN, не настраивает межсетевой экран и не ставит прокси. Для HTTPS администратор настраивает обратный прокси и сертификаты на том же узле, где работает Reactor.

Для установки без сетевых функций или перехода с Network на Local:

```sh
cd ~/.config/omarchy/plugins/alexbic.reactor-ai-router
python3 -B ops/marketplace.py check --local
python3 -B ops/marketplace.py install --local
```

При переходе на Local установщик снимает сетевые привязки и с подтверждением Polkit удаляет только свой Helper. Настройки моделей и провайдеров сохраняются. Если позже снова установить Network, старые адреса и режим Proxy не включатся сами. Для **временного отключения** вместо смены профиля выберите **Локально → Отключить сетевой доступ** или выполните `reactorctl network-off`: Helper останется, а доступ можно будет включить заново.

### Если установка прервалась

После отказа в Polkit установщик не повторяет запрос автоматически. Служба Reactor может остаться остановленной. [Проверьте службу, сокеты и порты](../ops/ROLLBACK.md#проверка--verification) до повтора.

- Чтобы завершить установку, повторите `check` и `install` из примеров выше, явно указав нужный профиль (`--network` или `--local`).
- Чтобы остаться на Local и убрать Helper, который успел установить этот экземпляр Reactor при неудачном переходе на Network, повторите `python3 -B ops/marketplace.py install --local` и подтвердите удаление в Polkit. Не удаляйте файлы Helper вручную.

### Адреса клиентов

В профиле **Network** строка **Доступ** показывает действующий режим, а не доступность с другого устройства. В `reactorctl status` сверяйте `accessProfile` (профиль установки) и `network.mode` (`local`, `vpn` или `proxy`); верхнее поле `mode` относится к модели. Вкладки **Локально**, **VPN** и **Reverse Proxy** меняют только вид панели. Переход на **Локально** не отключает сетевой доступ.

На вкладке **VPN** выберите **Добавить** у нужного адреса. Если одна пара уже активна, откройте **Настройки** для добавления следующей. При нескольких активных парах используйте список **VPN-адрес**. **Настройки → Отключить** снимает выбранную привязку. В режиме прокси кнопка **Заменить прокси** переключает доступ на выбранную VPN-пару. На вкладке **Reverse Proxy** введите внешний `https://host[:port]/v1` и нажмите **Применить**: это заменяет все VPN-привязки. Для отключения всех сетевых адресов выберите **Локально → Отключить сетевой доступ**.

Нажмите **Копировать** для адреса API или **cURL** для примера запроса к этому адресу. Панель не выполняет команду. Если адрес исчез из списка в **cURL**, выберите актуальный адрес заново.

В таблице и примерах указаны порты по умолчанию.

| Режим | Базовый URL клиента | Где Reactor принимает запросы |
| --- | --- | --- |
| Local (по умолчанию) | `http://127.0.0.1:19480/v1` | Только на этом компьютере. Прямые локальные запросы к моделям могут работать без токена. |
| VPN-only | `http://192.0.2.1:19482/v1` | Только на выбранных VPN-интерфейсах и IP. На каждом маршруте HTTP защищён туннелем. |
| HTTPS через обратный прокси | `https://reactor.example.test/v1` | На `127.0.0.1:19482` за nginx или Caddy на том же узле. Клиент подключается к прокси по TLS на порту `443`. |

Локальный API остаётся доступен на `127.0.0.1:19480` в обоих удалённых режимах. **Не проксируйте и не пробрасывайте этот порт:** у него другие правила авторизации. Без профиля Network даже сохранённый `private/network.json` не включает удалённый доступ. После обновления проверьте режим, а не полагайтесь на прежний адрес.

В обоих удалённых режимах `networkPort` в `private/config.json` задаёт порт сетевого API Reactor: целое число от `1` до `65535`, по умолчанию `19482`. Если выбрали другой порт, замените `19482` в примерах ниже. Привилегированные порты могут быть недоступны службе. Выберите свободный непривилегированный порт, не повышайте права службы.

При обычном перезапуске **в пределах профиля Network** автоматическое восстановление ранее включённого удалённого режима возможно только после штатной остановки: служба должна успешно сохранить выбранный режим при остановке и повторно проверить его при запуске. После перезапуска сверьте все открытые адреса: не рассчитывайте, что восстановится весь набор. Недостающие пары добавьте вручную после проверки. Если служба аварийно завершила работу, после запуска проверьте состояние доступа и включите нужный режим заново вручную. Для HTTPS отдельно проверьте прокси и сертификат.

Далее команды `reactorctl network-*` относятся только к профилю Network. Примеры предназначены для изолированного стенда с разрешёнными тестовыми устройствами. Имена, адреса и пути условны. Не меняйте рабочие туннели, DNS, правила межсетевого экрана или конфигурацию действующего прокси ради проверки.

## Сетевой токен

На `19482` каждый запрос к поддерживаемым маршрутам `/v1/` требует заголовка `Authorization` со схемой `Bearer`, включая `GET /v1/models` и запросы от прокси с того же компьютера. Защищённый транспорт не заменяет токен, а токен не шифрует HTTP.

У всех сетевых адресов **один общий токен**, а не отдельный ключ на каждую сеть. Удаление адреса и `network-off` не меняют токен. Для отзыва доступа недостаточно отключить и снова включить сеть. Для ротации при включённом сетевом доступе используйте `reactorctl network-rotate`. Новые запросы со старым токеном будут отклонены на всех адресах. Обновите его у всех разрешённых клиентов.

На активной вкладке **VPN** или **Reverse Proxy** откройте **Настройки**. Кнопка **Копировать** у токена копирует только секрет, значок глаза показывает его на 15 секунд. Передайте его второму устройству по защищённому каналу и сохраните в хранилище секретов клиента. Если клиент сам добавляет `Bearer`, в поле API key укажите только значение токена. Не используйте ключ владельца `private/api.key`, ключ сопряжения `private/pair.key` или ключ облачного провайдера.

Не помещайте токен в URL, аргументы команд, историю оболочки, конфигурацию прокси или журналы. Отключите запись заголовков и тел запросов в диагностике клиента и прокси. Прокси должен передавать заголовок клиента, а не добавлять собственный токен всем посетителям.

Сетевой токен даёт доступ только к локальным исполнителям, не к управлению службой. Если включён JEV, при выборе AUTO часть запроса может уйти внешнему селектору. Для [строго локальной обработки](../README.md#локальный-режим-и-конфиденциальность) передавайте `X-Reactor-Local-Only: 1` в каждом запросе.

### cURL на клиенте

Для сетевых команд панели нужен **curl 8.3.0 или новее**: `--variable %REACTOR_TOKEN` читает переменную окружения, а `--expand-header` подставляет значение внутри curl. Не заменяйте шаблон на `$REACTOR_TOKEN` в аргументе `-H`: оболочка передаст секрет в командной строке процесса. Текст POST виден в аргументах и может сохраниться в истории. Используйте только тестовый текст.

После [проверки маршрута или TLS без токена](#проверка-на-стенде) выполните этот пример в Bash на доверенном клиенте. Для VPN замените URL на точный адрес выбранной пары с `/models` после `/v1`. Введите токен только в скрытом приглашении. Переменная создаётся в подоболочке; не сохраняйте её в профиле оболочки. Вместо команды `curl` внутри скобок можно вставить команду панели. Для чата без JEV и облака добавьте `-H 'X-Reactor-Local-Only: 1'` перед URL: панель его не добавляет.

```bash
(
  set +x
  IFS= read -rs -p 'REACTOR_TOKEN: ' REACTOR_TOKEN || exit 1
  printf '\n'
  [[ -n $REACTOR_TOKEN ]] || exit 1
  export REACTOR_TOKEN
  curl -q --noproxy '*' --max-time 10 -sS -w '\nHTTP %{http_code}\n' \
    --variable %REACTOR_TOKEN \
    --expand-header 'Authorization: Bearer {{REACTOR_TOKEN:trim}}' \
    'https://reactor.example.test/v1/models'
)
```

## VPN-only

Сначала ограничьте доступ к TCP `19482` в каждой сети правилами VPN и межсетевого экрана. Разрешите подключение только нужным клиентам через соответствующий туннель. Reactor не создаёт туннели и не меняет правила автоматически.

### Правило UFW для VPN

Откройте **VPN → Настройки** для активной пары «интерфейс + IPv4-адрес». Нужны уже включённый UFW (`ENABLED=yes`), доступные для чтения `ufw.conf` и `user.rules` в `/etc/ufw/` и однозначный прямой маршрут ядра к частной подсети (RFC 1918). Для `/32`, адресов с `peer`, пересекающихся маршрутов и адресов вне этих диапазонов автоматического правила нет. Например, тестовый `192.0.2.1` ниже для UFW не подходит. Если активных пар несколько, настраивайте их по одной. Правило разрешает входящие TCP-соединения из всей подключённой частной подсети только через этот интерфейс, на выбранный IPv4-адрес и порт сетевого API. Если доступ нужен лишь части подсети, обратитесь к администратору.

Нажмите **Добавить правило** или **Удалить правило**. Сверьте подсеть, интерфейс, адрес и порт, затем нажмите **Подтвердить** в панели и разрешите действие в Polkit. Reactor управляет только своим правилом при точном совпадении всех параметров. Чужие и неоднозначные правила он не меняет. IPv6 и сложные схемы настраивает администратор.

После подтверждения в панели её закрытие не отменяет операцию. Чтобы отменить запрос, отклоните его в окне Polkit. Не меняйте правила UFW параллельно. Перед повторной попыткой нажмите **Обновить** и проверьте состояние правила.

**Правило сохранено** означает, что запись есть в конфигурации UFW. Reactor не включает UFW. Этот статус не подтверждает, что клиент может подключиться, и не отменяет требование сетевого токена.

Если правило больше не нужно, **удалите его, пока пара активна**, до смены адреса, порта, режима или профиля и до удаления Reactor. Эти действия и потеря туннеля не удаляют правило. Нажмите **Обновить** и убедитесь, что показано **Правила нет**. Если пара уже недоступна или возник конфликт, попросите администратора проверить оставшееся правило; не открывайте доступ заново ради очистки.

### Выбор адресов

На узле Reactor выполните `reactorctl network-info`. Это список возможностей, а не разрешений. Ответ содержит три поля:

- `interfaces` — подтверждённые пары «интерфейс и IP», которые можно выбрать;
- `helper` — состояние Helper: `ready` (получен корректный снимок, но не обязательно подтверждены все VPN-клиенты), `absent` (нет сокета) или `unavailable` (не удалось получить подтверждение);
- `observed` — число обнаруженных устройств, включая физические, без loopback. Это не счётчик открытых адресов.

Выбирайте **адрес узла Reactor**, а не клиента. Одновременно можно включить до **16 пар**. IPv4 и IPv6 одного интерфейса считаются разными парами. Копируйте IP точно из `interfaces`, без маски подсети и без скобок. Reactor привязывает сокет и к IP, и к интерфейсу (`SO_BINDTODEVICE`), для IPv6 задаёт `IPV6_V6ONLY`. При ошибке привязки другой адрес не подставляется. Прямой доступ через LAN и привязка ко всем адресам (`0.0.0.0` или `::`) запрещены.

| Команда | Действие |
| --- | --- |
| `reactorctl network-add vpn:<name>:<ip>` | Из Local включает VPN-only с этой парой, из VPN-only добавляет её к остальным. В Proxy недоступна. |
| `reactorctl network-remove vpn:<name>:<ip>` | Удаляет только указанную пару. После последней пары остаётся Local. |
| `reactorctl network-on vpn:<name>:<ip>` | Заменяет весь прежний выбор одной парой. Для добавления второго адреса используйте `network-add`. |
| `reactorctl network-on proxy:https://reactor.example.test/v1` | Заменяет все VPN-привязки режимом [HTTPS](#https). |
| `reactorctl network-off` | Отключает все сетевые адреса Reactor и возвращает Local. |

При замене через `network-on` старые адреса могут закрыться, даже если новый не удалось открыть. Проверьте `reactorctl status` после ошибки.

Пример для двух сетей на стенде. Подставьте пары из `interfaces`:

```sh
reactorctl network-add vpn:wg0:192.0.2.1
reactorctl network-add vpn:wg1:2001:db8::1
```

Клиент первой сети использует `http://192.0.2.1:19482/v1`, второй — `http://[2001:db8::1]:19482/v1`. В URL для IPv6 нужны скобки. Перед передачей токена проверьте маршрут до каждого адреса через соответствующий туннель.

Чтобы отключить только первую сеть, оставив вторую доступной:

```sh
reactorctl network-remove vpn:wg0:192.0.2.1
```

### Если интерфейса нет в списке

Одного имени интерфейса или наличия IP недостаточно. Нужны `/usr/bin/ip` (iproute2), интерфейс с `UP` и `LOWER_UP` без `master` и уникальный действующий адрес со `scope global`, не link-local. Reactor сверяет имя, индекс и тип интерфейса с данными ядра Linux.

| VPN | Что нужно для подтверждения пары |
| --- | --- |
| Нативный WireGuard (в том числе NetBird в режиме ядра) | Активный интерфейс типа `wireguard` с назначенным IP. Отображается как WireGuard независимо от имени. Для самой проверки Helper не нужен. |
| ZeroTier | Нужен Helper. Он проверяет статус `OK`, `bridge=false`, уникальность ID сети и имени TAP-интерфейса (`portDeviceName`), совпадение IP с `assignedAddresses`. |
| Tailscale (TUN) | В `tailscale status --json` нужны `TUN=true`, `BackendState=Running` и адрес интерфейса в `TailscaleIPs`. |
| NetBird (TUN) | В `netbird status --json` нужны `interfaceType=Userspace`, `management.connected=true` и совпадающий `netbirdIp`. |

**ZeroTier в профиле Network.** Обнаружив подходящий TAP, Helper сначала вызывает `/usr/bin/zerotier-cli listnetworks -j` от root. Если запустить или завершить команду не удалось (включая ненулевой код выхода или тайм-аут), Helper пробует `reactor-zt-status.socket` (`/run/reactor-zt-status.sock`, `root:root`, `0600`, `Accept=yes`). Успешно завершившийся вызов окончателен: даже при `ACCESS_DENIED`, пустом списке или некорректном JSON повторного запроса через сокет нет.

При запуске основного сокета Helper systemd пропускает запуск вспомогательного, если `/usr/bin/zerotier-cli` не является исполняемым файлом. Для каждого подключения systemd запускает отдельный экземпляр `reactor-zt-status@.service` с `User=zerotier-one`. Он выполняет только `/usr/bin/zerotier-cli listnetworks -j`. Для этого пути нужна системная учётная запись `zerotier-one` с доступом к локальной службе ZeroTier. Это канал чтения статуса, а не сетевой мост: команд от клиента он не принимает и внешний порт не открывает.

В обоих случаях Helper от имени root проверяет те же поля и передаёт Reactor только снимок подтверждённых пар с данными для сверки, включая ID сети ZeroTier, а не исходный список сетей. В `network-info` ID сети не выводится. Если статус недоступен, Reactor не предлагает неподтверждённое устройство. Не копируйте токен ZeroTier и не меняйте права доступа к его файлу.

Один IP на нескольких интерфейсах не подходит. Для **Tailscale (TUN) и NetBird (Userspace)** адрес должен однозначно соответствовать активному клиенту. Одного CLI недостаточно ни с Helper, ни без него. Через локальный Unix-сокет провайдера нужно определить демона с UID 0 в том же сетевом пространстве имён. Нужна поддержка `SO_PEERPIDFD` ядром. В `/proc` для его дескриптора TUN должно быть указано точное имя проверяемого интерфейса.

Linux может запретить изолированному Helper без capabilities читать сведения о более привилегированном демоне в `/proc`. Статус `ready` подтверждает получение корректного снимка, но не подтверждает TUN. Не расширяйте права Helper и не ослабляйте изоляцию. Если подтвердить TUN не удалось, Reactor не предлагает эту пару в `network-info`, а для уже выбранной пары закрывает доступ при обнаружении сбоя. Эта проверка дескриптора не нужна для нативного WireGuard и TAP ZeroTier.

### Если VPN отключилась

Reactor проверяет локальные интерфейсы и адреса, а не связь с удалённым узлом. Между опросами каждой пары проходит одна секунда, сам опрос тоже занимает время. Reactor принимает снимок Helper возрастом до 4 секунд. Это не срок отключения: потеря IP может быть видна не сразу.

При потере интерфейса, IP или подтверждения Reactor закрывает каждую затронутую привязку. Смена индекса интерфейса, источника подтверждения (Helper или локальная проверка), типа VPN или ID сети ZeroTier тоже считается потерей. При общем сбое могут закрыться сразу несколько привязок. Остальные подтверждённые пары продолжают работать. Если не осталось ни одной, режим меняется на Local. Локальный API на `127.0.0.1:19480` остаётся доступным.

Новый интерфейс не получает доступ автоматически. Возвращение прежнего интерфейса или IP тоже не открывает порт. Заново проверьте `reactorctl network-info` и явно добавьте нужную пару через `reactorctl network-add vpn:<name>:<ip>`. Команда `network-on` вместо этого уберёт остальные пары.

## Linux systemd Helper

### Штатная установка в профиле Network

`install --network` с согласия пользователя в Polkit устанавливает системные модули Helper, юниты `reactor-network-helper.service`, `reactor-network-helper.socket`, `reactor-zt-status.socket` и `reactor-zt-status@.service` и назначает пользователю Reactor только основной сокет `/run/reactor-network-helper.sock`. Вспомогательный сокет ZeroTier остаётся доступен только root. Вручную копировать файлы и включать юниты не нужно. **Сам Reactor работает от обычного пользователя.** Helper запускается по обращению к основному сокету, наблюдает за интерфейсами и помогает подтвердить VPN. Его запуск не разрешает подключения и не открывает TCP-порт. Helper не меняет UFW: это отдельное действие клиента через Polkit.

### Отдельная ручная установка

`ops/marketplace.py` работает только в копии, созданной `omarchy plugin add`. Он проверяет конфликты с существующей командой `reactorctl`, службой и прежним ID плагина. Не запускайте установщик из ручного checkout и не устанавливайте вторую копию поверх первой. Сторонний или установленный вручную Helper установщик не перезаписывает и не удаляет. При конфликте остановитесь и обратитесь к администратору этой установки.

Установка Helper сама по себе не выбирает профиль Network. `ops/agents_panel.py` профиль не меняет; при отсутствии `private/access-profile` служба использует Local. За ручную установку Helper отвечает доверенный администратор. Модули в `/usr/local/lib/reactor-network-helper/`, юниты и файл с переопределением `SocketUser` должны быть одной проверенной версии и принадлежать `root:root` (файлы `0644`, каталоги `0755`). Не запускайте код из пользовательской копии от root и не указывайте её в `ExecStart` даже через символьные ссылки. Задайте `SocketUser` локального пользователя Reactor только для `reactor-network-helper.socket`, сохранив режим `0600`. Сетевой токен для установки не нужен.

### Диагностика Helper

В профиле Network проверьте без повышения прав:

```sh
systemctl is-active reactor-network-helper.socket
stat -c '%U %a %n' /run/reactor-network-helper.sock
reactorctl network-info
```

Ожидаются `active`, логин пользователя Reactor с правами `600` и поле `"helper": "ready"`. Один лишь статус `active` не подтверждает доступ пользователя к Helper. При `absent` проверьте наличие сокета, при `unavailable` — владельца, права и состояние юнитов. Не открывайте сокет другим пользователям. Если при `ready` нет нужной пары, проверьте [условия подтверждения VPN](#если-интерфейса-нет-в-списке).

Для ZeroTier отдельно проверьте `systemctl is-active reactor-zt-status.socket` и `stat -c '%U:%G %a %n' /run/reactor-zt-status.sock`. Если при запуске не было исполняемого `zerotier-cli`, отсутствие этого сокета ожидаемо. Когда сокет активен, ожидаются `root:root` и `600`. Это не доказывает, что `zerotier-one` может прочитать статус. Шаблон `reactor-zt-status@.service` не должен работать постоянно.

### Отключение Helper

Остановка Helper не заменяет `reactorctl network-off`: например, проверка нативного WireGuard не зависит от Helper. Чтобы убрать управляемый Helper, [перейдите на профиль Local](#как-выбрать-профиль). Для [удаления Reactor](../README.md#removal) команда `python3 -B ops/marketplace.py remove` с подтверждением Polkit удаляет и свой Helper, сохраняя пользовательские данные. Сначала завершите `remove`, только затем удаляйте плагин из Omarchy.

Проверьте `systemctl is-enabled reactor-network-helper.socket` и `systemctl is-active reactor-network-helper.socket reactor-network-helper.service reactor-zt-status.socket`. После удаления управляемых юнитов они не должны быть включены или активны; сообщение об отсутствии удалённого юнита допустимо. В профиле Local проверяйте [открытые порты](#проверка-на-стенде), а не `network-info`.

## HTTPS

```text
клиент → HTTPS :443 → nginx или Caddy → HTTP 127.0.0.1:19482 → Reactor
                       └──────────── один узел ────────────────┘
```

TLS завершается на прокси. Оба процесса должны видеть один и тот же loopback: в отдельном сетевом пространстве контейнера `127.0.0.1` указывает на сам контейнер. Не заменяйте его адресом LAN. Извне доступен только HTTPS, не HTTP на `80` и не порты Reactor. Ограничьте доступ к прокси разрешёнными клиентами на уровне сети.

### Имя и сертификат

Для примера `reactor.example.test` нужен стендовый DNS и сертификат с этим именем в SAN от доверенного тестового центра сертификации (CA). Для собственного домена подходит сертификат доверенного публичного или внутреннего CA. Прокси нужны полная цепочка сертификатов и соответствующий закрытый ключ. Доступ к ключу ограничьте службой прокси; клиенту он не нужен. Предусмотрите продление сертификата до истечения срока.

Клиент должен проверять имя, срок действия и цепочку до доверенного корневого CA. Для внутреннего CA используйте проверенный корневой сертификат в хранилище доверия тестового клиента. Не отключайте проверку TLS. Сначала проверьте HTTPS **без токена**. Не отправляйте токен по HTTP даже в расчёте на перенаправление.

### Настройка на стенде

Подготовьте **один** из примеров ниже с соответствующими именем и путями к сертификатам. На узле Reactor укажите внешний URL, который будет использовать клиент:

```sh
reactorctl network-on proxy:https://reactor.example.test/v1
```

Эта команда открывает сетевой API только на `127.0.0.1:19482`. Она не устанавливает прокси, не выпускает сертификат и не подтверждает работоспособность HTTPS. В клиенте нужен URL `https://reactor.example.test/v1` без префикса `proxy:`.

### nginx

Блок `server` для контекста `http` отдельного тестового экземпляра nginx:

```nginx
server {
    listen 443 ssl;
    server_name reactor.example.test;
    ssl_certificate     /etc/reactor-tls/fullchain.pem;
    ssl_certificate_key /etc/reactor-tls/privkey.pem;
    access_log off;

    location /v1/ {
        proxy_pass http://127.0.0.1:19482;
        proxy_http_version 1.1;
        proxy_set_header Host $host;
        proxy_set_header Authorization $http_authorization;
        proxy_set_header Connection "";
        proxy_buffering off;
        proxy_cache off;
        gzip off;
        proxy_read_timeout 600s;
    }

    location / { return 404; }
}
```

У `proxy_pass` после порта нет `/`: запрос `/v1/models` должен дойти до Reactor как `/v1/models`, а не `/models`. Отключение буферизации позволяет получать события SSE по мере генерации.

### Caddy

Самостоятельный `Caddyfile` для стенда с готовым сертификатом. Глобальная настройка отключает автоматические HTTP-перенаправления для этого экземпляра.

```caddyfile
{
    auto_https disable_redirects
}

https://reactor.example.test {
    tls /etc/reactor-tls/fullchain.pem /etc/reactor-tls/privkey.pem
    route {
        reverse_proxy /v1/* 127.0.0.1:19482 {
            flush_interval -1
        }
        respond 404
    }
}
```

Caddy передаёт `Authorization` клиента по умолчанию. `reverse_proxy` сохраняет `/v1/`, а `flush_interval -1` отправляет данные сразу. Не используйте `handle_path`: он удалит префикс. Оба примера оставляют пути вне `/v1/` закрытыми.

## Проверка на стенде

Это сценарий ручной проверки на изолированном стенде, а не отчёт о проведённых испытаниях. Сопоставьте локальное состояние и результат **со второго устройства**. Запрос к собственному адресу сервера не проверяет доступ через VPN или из LAN. Ни локальные тесты, ни [изолированная проверка HTTP за прокси](../tests/live_network.py) не проверяют внешний TLS или реальный VPN. На узле Reactor сверьте `reactorctl status` и порты без вывода данных процессов:

```sh
ss -ltn '( sport = :19480 or sport = :19482 )'
```

1. **Local.** В профиле Local проверьте копирование адреса и cURL, отсутствие выбора VPN и Proxy и наличие только `127.0.0.1:19480`. После перехода на Network до выбора режима по-прежнему ожидается только этот адрес. После выбора VPN-only на `19482` должны быть только выбранные VPN-адреса, а в режиме HTTPS — только `127.0.0.1`. Проверьте IPv4 и IPv6. Привязка ко всем адресам недопустима.
2. **Доверие и авторизация.** Для HTTPS на клиенте с настроенным доверием выполните запрос без ключа:

   ```sh
   curl -q --noproxy '*' --max-time 5 -sS -o /dev/null -w '%{http_code}\n' https://reactor.example.test/v1/models
   ```

   Ожидается `401`, а не `200`, перенаправление или ошибка сертификата. Ошибка имени или недоверенный CA должны прерывать TLS до отправки секрета. В режиме HTTPS такой же запрос без ключа непосредственно на `http://127.0.0.1:19482/v1/models` с узла Reactor тоже должен дать `401`. Для VPN-only проверьте `401` на каждом выбранном VPN-адресе из соответствующей сети. В примерах ниже замените адреса на стендовые. Запускайте только команды для настроенных семейств IP:

   ```sh
   curl -q --noproxy '*' --max-time 5 -sS -o /dev/null -w '%{http_code}\n' http://192.0.2.1:19482/v1/models
   curl -q --noproxy '*' --max-time 5 -sS -o /dev/null -w '%{http_code}\n' 'http://[2001:db8::1]:19482/v1/models'
   ```

3. **Запрос с правами.** В клиенте с защищённым полем API key или в [примере cURL](#curl-на-клиенте) неверный сетевой токен должен дать `401`, действующий — `200` и каталог моделей. На стенде выполните `reactorctl network-rotate`: для новых запросов старый токен должен дать `401` на всех активных адресах, новый — `200`. Для проверки SSE отправьте несекретный текст тестовой локальной модели через `POST /v1/chat/completions` с `stream: true` и `X-Reactor-Local-Only: 1`. Проверьте `X-Reactor-Local-Only: 1` в заголовках ответа и поступление событий до конца генерации.
4. **Прямой HTTP и LAN.** Без токена проверьте с другого устройства LAN-адрес узла на портах `19480` и `19482`, а в режиме HTTPS также внешний адрес на `80`, `19480` и `19482`. Соединения должны быть заблокированы. Даже `401` здесь означает, что HTTP-порт доступен. Для VPN-only повторите запрос **к тому же VPN-IP** через другой входной интерфейс стенда, без токена. Подтвердите маршрут и прохождение попытки до узла: отсутствие маршрута не проверяет привязку сокета. Не должно быть TCP-соединения. Верните маршрут через туннель и снова проверьте `401` без токена и `200` с ним. Повторите для IPv4 и IPv6. Отдельно проверьте запрет для устройств, исключённых правилами VPN или межсетевого экрана.
5. **Две VPN-сети.** Из Local добавьте две пары из [примера](#выбор-адресов), заменив их адресами стенда. Проверьте через `ss` обе привязки и запросите `GET /v1/models` из каждой сети. С одним и тем же действующим сетевым токеном ожидается `200` на обоих адресах. Удалите первую пару через `network-remove`: вторая должна продолжить отвечать. Снова добавьте первую через `network-add`.
6. **Сбой одной сети.** На стенде отключите первый туннель или уберите его IP. Когда Reactor обнаружит потерю, первая привязка должна исчезнуть, вторая по-прежнему должна отдавать каталог. Восстановите туннель. Убедитесь, что первая пара вернулась в `interfaces`, но порт на ней остался закрыт.
7. **Новая сеть.** Подключите третий тестовый VPN-интерфейс с уникальным IP. Проверьте его обнаружение через `network-info` и отсутствие новой привязки в `ss`. Из третьей сети без токена проверьте, что соединение с новым IP на `19482` не устанавливается. Явно добавьте первую пару и убедитесь, что доступны только первая и вторая. Отключите оба туннеля по очереди. После обнаружения потери последней пары должен остаться только Local на `127.0.0.1:19480`. Восстановите туннели: без нового выбора порт `19482` не должен открыться.
8. **Отключение всех адресов.** Снова включите обе пары. Повторите этот шаг отдельно в режиме Proxy. Выполните `reactorctl network-off` и повторите проверку портов. `19482` должен исчезнуть. Отдельный прокси может по-прежнему принимать TLS-соединения, но не должен отдавать каталог или переключаться на `19480`.
9. **UFW (отдельный тест).** На стенде с включённым UFW выберите активную пару с [подходящей подсетью](#правило-ufw-для-vpn), например `10.77.0.1/24` без пересекающихся маршрутов. Начните с **Правила нет**. Проверьте, что отмена в Polkit не добавляет правило. После явного добавления проверьте **Правило сохранено**, точные параметры в UFW и доступ со второго устройства. Удалите это правило в панели, подтвердите оба запроса, нажмите **Обновить** и проверьте **Правила нет** и отсутствие записи в UFW. Сверьте, что другие правила не изменились.
10. **Смена профиля.** При активном VPN-only или Proxy перейдите на профиль Local. Проверьте, что `19482` закрыт, управляемый Helper удалён, а настройки моделей и провайдеров сохранились. Вернитесь на Network и убедитесь, что до явного выбора ни прежние VPN-адреса, ни прокси не получают доступ к API. Если стенд больше не нужен, выполните [явное удаление](../ops/ROLLBACK.md#удаление-из-каталога--marketplace-removal), проверьте отсутствие портов Reactor и управляемых сокетов Helper. Уберите тестовый маршрут прокси отдельно.

## English summary

**Upgrading from a LAN or wildcard listener?** First [close legacy access and check the actual port](../ops/ROLLBACK.md#legacy-lan). Updating the checkout and running `check` do not stop the old service. If setup fails, check the port again rather than relying on the new panel.

**Before you start.** The built-in Omarchy Agents panel must already be installed. If its files are missing, the Reactor installer stops before making any changes. Use an installer from a trusted source. The SHA-256 checksums in the Polkit dialog verify file integrity, not the author's identity.

**Installation profiles.** Follow the [Omarchy installation instructions](../README.md#installation). Run `python3 -B ops/marketplace.py check` and then `python3 -B ops/marketplace.py install` as the desktop user in `~/.config/omarchy/plugins/alexbic.reactor-ai-router`. Both commands accept either `--local` or `--network`, never both. Without a flag, new installations and legacy upgrades without a saved profile default to **Local**. Updates keep the saved profile. The profile controls whether remote access can be configured, not which clients may connect. Restrict clients through VPN, proxy and firewall policies. The loader, cloud providers, JEV and AUTO are independent of the profile.

**Local** keeps the loopback API, URL copying and cURL examples, without the Helper, network interface scans, VPN or Proxy controls, or remote API management. Apps on this machine can use `http://127.0.0.1:19480/v1` without a token. Never forward this port.

**Network.** On first setup or when switching from Local, `install --network` installs the system [Helper](#linux-systemd-helper) with Polkit approval. It does not open a network port. Stay in Local mode or choose **VPN-only** or **HTTPS (Proxy)**, never both. `reactorctl network-off` returns to Local mode without removing the Helper. To switch profiles, `install --local` clears remote bindings and removes only the managed Helper with approval. Model and provider settings stay intact. Switching back to Network does not restore old routes. On [updates](../README.md#updates) within Network, Polkit approval is required and previously active listeners may return. `--native` selects the loader only when creating the configuration. The [manual panel installer](../README.md#установка-и-обновление-интерфейса) does not set an access profile; without `private/access-profile` the service starts in Local.

In the panel, **Access** shows the active mode, not proof of remote connectivity. In `reactorctl status`, check `accessProfile` and `network.mode` (`local`, `vpn` or `proxy`); the top-level `mode` is the model selection. Browsing **Local**, **VPN** or **Reverse Proxy** does not change access. Select an active URL, then click **Copy** or **cURL**. If the cURL target disappears, select a valid one again.

On **VPN**, use **Add** or **Replace proxy**. Open **Settings** to add another pair or **Remove** the selected one. Use **VPN address** to switch between active pairs. On **Reverse Proxy**, enter `https://host[:port]/v1` and click **Apply** to replace all VPN listeners. A failed replacement can leave the old listeners closed. To stop remote access, choose **Local → Disable network access**.

**Optional UFW rule.** Under **VPN → Settings**, the active IPv4 pair needs an unambiguous, directly connected RFC 1918 subnet. No `/32`, peer addresses, overlapping routes or documentation addresses like `192.0.2.1`. UFW must already be enabled (`ENABLED=yes`), with readable `/etc/ufw/ufw.conf` and `/etc/ufw/user.rules`. If several pairs are active, configure them one at a time. The rule allows inbound TCP from the connected private subnet on that interface to that exact address and API port. Each change requires explicit confirmation in the panel and Polkit approval. Reactor never enables UFW or changes unrelated or ambiguous rules. **Rule saved** does not prove that a client can connect. Remove an unneeded rule **while the pair is still active**. Losing a tunnel, changing addresses, ports, modes or profiles, disabling access and uninstalling Reactor all leave the rule in place. If the pair is gone, ask the administrator to clean up; do not reopen access just to remove a rule. Leave IPv6 and complex policies to an administrator.

Once you confirm in the panel, closing it does not cancel the operation. To cancel, decline the request in the Polkit dialog. Do not edit UFW rules while the operation is in progress. Before retrying, click **Refresh** and check the rule status.

**Interrupted installation.** If you decline the Polkit request, the installer does not prompt again automatically. The Reactor service may remain stopped. [Check the service and sockets](../ops/ROLLBACK.md#проверка--verification) before retrying. To finish, rerun `check` and `install` with an explicit `--network` or `--local` flag. To stay on Local and remove this installation's Helper after a failed switch to Network, rerun `python3 -B ops/marketplace.py install --local` and approve removal in Polkit. Do not delete Helper files by hand.

**VPN-only.** Restrict each tunnel to authorized clients. `reactorctl network-info` reports `interfaces` (verified choices), `helper` (`ready`, `absent` or `unavailable`) and `observed` (device count including physical interfaces, excluding loopback). Discovery grants no access. Only unique, usable global-scope addresses on active links qualify. Kernel WireGuard, including kernel-mode NetBird, is recognized by link type, not name. Reactor binds each socket to both the IP and the interface (`SO_BINDTODEVICE`), with `IPV6_V6ONLY` for IPv6. Direct LAN and wildcard binds are not allowed.

- `reactorctl network-add vpn:<name>:<ip>` starts from Local or adds to VPN-only, up to **16** simultaneous interface/address pairs. IPv4 and IPv6 on the same interface count separately. Use the server IP exactly as listed, without brackets or a subnet mask. Use brackets around IPv6 in URLs.
- `reactorctl network-remove vpn:<name>:<ip>` removes just that pair. A failed check also closes only the affected pair. Losing or removing the last pair returns to Local. New and returning addresses require explicit selection.
- `reactorctl network-on vpn:<name>:<ip>` replaces the entire selection with one pair. `reactorctl network-off` disables all remote listeners.

### ZeroTier status bridge

For a usable TAP, the Helper first runs `/usr/bin/zerotier-cli listnetworks -j` as root. If execution fails, times out or exits nonzero, it can read `reactor-zt-status.socket` (`/run/reactor-zt-status.sock`, `root:root`, `0600`, `Accept=yes`). A successful exit is final, even for `ACCESS_DENIED`, an empty list or invalid JSON.

When the main Helper socket starts, systemd skips the status socket if `/usr/bin/zerotier-cli` is not executable. Each connection starts a short-lived `reactor-zt-status@.service` running only the same command as `User=zerotier-one`. This path needs that account and permission to query the local ZeroTier service. The socket accepts no commands and opens no external port. It is not a network bridge.

In both cases, the Helper runs as root and checks the same fields: `OK` status, `bridge=false`, unique network ID and TAP name (`portDeviceName`), and an IP listed in `assignedAddresses`. The snapshot includes the ZeroTier network ID for verification, not the raw network list. `network-info` omits that ID. If status is unavailable, Reactor omits the unverified device. Do not copy the ZeroTier token or change its file permissions.

**Tailscale and userspace NetBird.** A TUN IP must match a single active client: `tailscale status --json` must show `TUN=true`, `BackendState=Running` and a matching `TailscaleIPs` entry, or `netbird status --json` must show `interfaceType=Userspace`, `management.connected=true` and a matching `netbirdIp`. With or without the Helper, the provider’s local Unix socket must identify a daemon running as UID 0 in the same network namespace. This requires kernel support for `SO_PEERPIDFD`. Its TUN descriptor in Linux `/proc` must name the same interface.

The sandboxed Helper has no Linux capabilities, so Linux may prevent it from reading a more privileged daemon’s `/proc` entries. `ready` means Reactor received a valid snapshot, not that the TUN device was verified. Do not grant extra privileges or weaken the sandbox. Reactor omits unverified pairs and closes their listeners. This descriptor check does not apply to native WireGuard or ZeroTier TAP.

**Monitoring.** Reactor waits one second between checks of each pair. It checks local state, not remote peer reachability. A changed interface index, verification source (Helper vs local), VPN type or ZeroTier network ID invalidates the binding. A shared failure can close several bindings at once. Stopping the Helper is not a substitute for `reactorctl network-off`: native WireGuard does not depend on it. Helper snapshots can be up to 4 seconds old. IP loss may not be visible immediately; 4 seconds is not a shutdown deadline.

**Helper.** Reactor runs unprivileged. The root Helper provides read-only observations, not UFW changes. Check `systemctl is-active reactor-network-helper.socket`, `stat -c '%U %a %n' /run/reactor-network-helper.sock` and `reactorctl network-info`. Expect `active`, the Reactor user with mode `600`, and `helper` set to `ready`. An active socket alone is insufficient. Native WireGuard verification does not need the Helper; ZeroTier requires it. The marketplace installer checks for conflicts and does not run from a separate manual checkout or replace a manually installed Helper. Never run a user-writable checkout as root.

**HTTPS.** `reactorctl network-on proxy:https://reactor.example.test/v1` replaces all VPN listeners with `127.0.0.1:19482`. An administrator must configure the proxy and TLS certificates on the same host using [nginx](#nginx) or [Caddy](#caddy). Preserve `/v1/`, `Authorization` and SSE. The proxy must share the same loopback namespace. Do not inject a shared token, log credentials or forward `19480`. Verify the certificate chain, validity and hostname before sending credentials. The command neither installs nor tests the proxy.

Both modes use `networkPort` (integer `1`–`65535`, default `19482`). Choose an unprivileged port. After a restart, verify each listener. Restoration within the Network profile requires a clean shutdown, saved state and successful startup checks.

### Client cURL

Every remote API route, including `GET /v1/models` and requests from a same-host proxy, requires **one shared network Bearer token**. In the active VPN or Reverse Proxy tab open **Settings** and use **Copy** next to the token, or reveal it for 15 seconds. Transfer it securely to the client. Never use an owner, pairing or provider key. Keep the token out of URLs, shell arguments, history, proxy configuration and logs. `network-off` does not rotate it. With remote access enabled, `reactorctl network-rotate` invalidates it for new requests on every address.

Use **curl 8.3.0+** for remote commands. After checking the route or certificate without credentials, run the [Bash example](#curl-на-клиенте) on a trusted client. For VPN replace the URL with the selected base URL followed by `/models`. Enter the token at the hidden prompt. The subshell exports `REACTOR_TOKEN` and curl expands `--variable %REACTOR_TOKEN` with `--expand-header` internally. Do not substitute `$REACTOR_TOKEN` in a `-H` argument. You can replace the curl command inside the subshell with the one from the panel. Use non-sensitive test text: POST data is visible in process arguments and may enter shell history.

The network token permits local models only, not administration or cloud execution. AUTO may still send text to the paid JEV selector. To prevent this, add `-H 'X-Reactor-Local-Only: 1'` before the URL on every chat or Responses request. The panel does not add it.

### Remote acceptance checks

These are manual checks for an isolated lab, not test results. [The loopback test](../tests/live_network.py) does not exercise a VPN peer or TLS termination. Use a **second device** for remote requests. Replace the example addresses and ports. Test both IPv4 and IPv6 where configured.

1. On the host run `ss -ltn '( sport = :19480 or sport = :19482 )'`. Local and a fresh Network installation should show only `127.0.0.1:19480`. VPN adds only the selected IPs on `19482`; Proxy adds only `127.0.0.1:19482`. No wildcard listeners.
2. In VPN mode, use two independent tunnels. On each, request `GET /v1/models` at the selected URL. In Proxy mode, repeat over HTTPS with a trusted certificate. Use the [no-token commands](#проверка-на-стенде) first: expect `401`, also on the host at `http://127.0.0.1:19482/v1/models` in Proxy mode. A wrong hostname or untrusted CA must fail TLS before any token is sent. Never disable verification.
3. An invalid token must return `401`; the same valid token must return `200` and the catalog on every active URL. Rotate it in the lab: verify `401` with the old token and `200` with the new one. For `POST /v1/chat/completions` with a local text model, send `stream: true` and `X-Reactor-Local-Only: 1`. Check the response header and incremental SSE delivery.
4. Without credentials, try the host’s LAN IP on `19480` and `19482`, and the proxy’s external address on `80`, `19480` and `19482`. TCP must not connect; even `401` means the port is exposed. In VPN mode route a request to the **same VPN IP** through a different ingress interface. Verify the attempt reaches that interface but cannot connect. A missing route proves nothing about the socket binding. Restore the correct tunnel route and repeat the positive check. Separately test denial for devices excluded by VPN or firewall policy.
5. Remove one pair and verify the other still works. Add it back, then bring down its tunnel or remove its IP. After detection, verify the affected listener disappears while the other still returns `200`. Restore the tunnel and add a third interface: discovery must not open either address. Lose the last active pair and verify only Local remains. Test `reactorctl network-off` separately in VPN and Proxy modes: `19482` must disappear. A running proxy must not return a catalog or fall back to `19480`.
6. For an optional UFW test, use a suitable lab subnet such as `10.77.0.0/24`. Start with **No rule found**. Cancel a proposed addition in Polkit and check that nothing changed. Use **Add rule → Confirm**, approve in Polkit, then **Refresh**. Verify **Rule saved**, the exact rule in UFW and the remote result separately. Use **Remove rule → Confirm**, approve in Polkit and refresh. Verify **No rule found**, absence in UFW and unchanged unrelated rules.
7. Switch to the Local profile. Verify the managed Helper and remote listeners are gone and model settings remain. Switching back to Network must not restore old routes. For [explicit removal](../README.md#removal), run `python3 -B ops/marketplace.py remove` without flags from the plugin checkout **before** removing the plugin. Verify the user service, managed Helper sockets and Reactor listeners are gone. Remove any dedicated proxy route separately.
