# Обновление, откат и удаление Reactor / Update, rollback and removal

**RU.** Выберите свой способ установки. Выполняйте только нужные блоки от обычного пользователя в разблокированном сеансе Omarchy. При ошибке остановитесь. Не устанавливайте вторую копию: имя службы, `reactorctl` и ID плагина общие.

**EN.** Choose the path that matches your installation. Run only the relevant blocks as the desktop user in an unlocked Omarchy session. Stop on error. Do not install a second copy: both use the same service name, `reactorctl` and plugin ID.

| Установка / Installation | Код / Code | Данные / Data (`private/`, `runtime/`, `.venv/`) |
|---|---|---|
| [Omarchy Marketplace](#marketplace) | `~/.config/omarchy/plugins/alexbic.reactor-ai-router` | `~/.local/share/omarchy-reactor-ai-router/` |
| [Ручная / Manual](#обновление-нативной-установки) | `~/Projects/omarchy-reactor-ai-router` или свой путь / or your custom path | В каталоге исходников / Inside the checkout |

**RU.** Дождитесь окончания запросов и загрузок. В каталоге кода запишите `git rev-parse HEAD` и проверьте `git status --short`. Сохраните вне проекта защищённую копию локальных изменений, `private/` с ключами, версий зависимостей, движков, юнита с переопределениями и настроек Agents. Проверьте отдельно медиафайлы, веса, проекторы и цели ссылок, включая отключённые модели. Git их не заменит. Не публикуйте копии и вывод диагностики.

**EN.** Let requests and downloads finish. In the code directory, record `git rev-parse HEAD` and check `git status --short`. Keep a protected backup outside the checkout of local changes, `private/` including keys, dependency versions, engines, the unit and its overrides, and Agents customizations. Check media, weights, projectors and symlink targets separately, including disabled models. Git is not a backup of these files. Keep backups and diagnostics private.

## Сначала проверьте сеть / Check remote access first

**RU.** До отключения VPN, смены адреса, порта, режима или профиля и удаления Reactor проверьте [правила UFW](../docs/REMOTE_ACCESS.md#правило-ufw-для-vpn), **пока каждая пара «VPN-интерфейс + IPv4» активна**. Удаляйте ненужные правила по одному. Сверьте интерфейс, подсеть, адрес и порт, выберите **Удалить правило**, подтвердите в панели и Polkit. Не меняйте правила параллельно.

**После ошибки** не повторяйте операцию. Обновление сведений (`firewall-info`) без повышения прав показывает только сохранённое состояние. В **VPN → Настройки** нажмите [Проверить обе стороны](../docs/REMOTE_ACCESS.md#сбой-изменения-ufw) через Polkit (`firewall-check`). При `saved-only` правила в ядре уже нет, но доступ может вернуться. Если Reactor подтвердил прерванное удаление, выберите **Завершить удаление** (`firewall-reconcile-remove`) и снова подтвердите в панели и Polkit. Изменится только файл. Снова проверьте отсутствие правила в ядре и файле.

При `live-only` доступ уже возможен. **Не сохраняйте разрешение ради очистки**: `firewall-reconcile-allow` закрепит его в файле. Если доступ нежелателен, закройте сетевой API командой ниже и проверьте порт. При несовместимом UFW, потере пары или подтверждения, конфликте либо сомнении в результате передайте администратору цель и параметры правила для [ручной сверки](../docs/REMOTE_ACCESS.md#сбой-изменения-ufw). Не открывайте VPN заново ради очистки.

**EN.** Before disconnecting a VPN, changing addresses, ports, modes or profiles, or uninstalling Reactor, review [UFW rules](../docs/REMOTE_ACCESS.md#optional-ufw-rule) **while each VPN interface + IPv4 pair is active**. Remove unneeded rules one at a time. Verify the interface, subnet, address and port. Choose **Remove rule** and confirm in the panel and Polkit. Do not edit rules in parallel.

**After an error**, do not repeat the operation. The refresh icon (`firewall-info`) reads only the file without elevation. In **VPN → Settings**, choose [Check both](../docs/REMOTE_ACCESS.md#ufw-after-an-error) with Polkit (`firewall-check`). With `saved-only`, the live rule is gone but access may return. If Reactor verifies the interrupted removal, choose **Finish removing** (`firewall-reconcile-remove`) and confirm again in the panel and Polkit. This changes only the file. Check again that the rule is absent from both sides.

With `live-only`, access may already be possible. **Do not save an allow rule for cleanup**: `firewall-reconcile-allow` would persist it. If access is unwanted, close the network API with the command below and verify the port. For unsupported UFW, a missing pair, lost evidence, a conflict or an uncertain outcome, give the administrator the intended policy and rule parameters for [manual review](../docs/REMOTE_ACCESS.md#ufw-after-an-error). Do not reopen the VPN just to clean up.

**RU.** Чтобы закрыть удалённый API, пока служба работает в профиле **Network**, выполните команду ниже. Она оставляет профиль и Helper. Вкладка **Локально** и остановка Helper не отключают доступ. Ни эта команда, ни смена профиля, ни удаление Reactor не убирают постоянные правила UFW или настройки внешнего HTTPS-прокси. Отключите ненужный маршрут прокси отдельно; не перенаправляйте его на локальный API.

**EN.** To close the remote API while the service is running under **Network**, use the command below. It keeps the profile and Helper. Viewing the **Local** tab or stopping the Helper does not disable access. Neither this command, a profile change nor uninstalling Reactor removes persistent UFW rules or external HTTPS proxy settings. Retire an unused proxy route separately; never point it at the local API.

```sh
reactorctl network-off >/dev/null
```

### Legacy LAN

**RU.** Если старая версия слушает LAN-адрес или `0.0.0.0`, закройте доступ **до обновления исходников**. Ни обновление файлов, ни `check` не останавливают прежнюю службу. Новая панель не доказывает, что порт закрыт.

1. Убедитесь, что ссылка `~/.local/bin/reactorctl` и пользовательский юнит `omarchy-reactor-ai-router.service` с учётом переопределений относятся именно к этой установке. При сомнениях не трогайте службу, обратитесь к её владельцу.
2. Пока старая служба работает, отключите доступ через прежнюю установленную версию: `~/.local/bin/reactorctl network-off >/dev/null`. Затем остановите только свою службу: `systemctl --user stop omarchy-reactor-ai-router.service`. Если `network-off` не сработала, всё равно остановите эту службу и не запускайте её до устранения ошибки.
3. До обновления и при любом отказе `check` или `install` проверьте через `ss -ltn`, что старой привязки нет на фактическом `networkPort` (по умолчанию `19482`, у вас он может быть другим). Если закрытие не подтверждено, не продолжайте. Для Marketplace завершите [установку](#marketplace) командой `install` и [проверьте результат](#проверка--verification).

**EN.** If the legacy service listens on a LAN address or `0.0.0.0`, close access **before updating the checkout**. Neither a checkout update nor `check` stops the old service. The new panel is not proof that the port is closed.

1. Verify that the `~/.local/bin/reactorctl` link and the `omarchy-reactor-ai-router.service` user unit, including overrides, belong to this installation. If unsure, leave the service alone and contact its owner.
2. While the old service is running, use the previously installed CLI: `~/.local/bin/reactorctl network-off >/dev/null`. Then stop only your matching service: `systemctl --user stop omarchy-reactor-ai-router.service`. If `network-off` fails, still stop that service and keep it stopped until you resolve the error.
3. Before updating and on any `check` or `install` failure, use `ss -ltn` to confirm the old listener is gone on the actual `networkPort` (default `19482`, or your custom port). Do not proceed if you cannot confirm closure. For Marketplace, complete [setup](#marketplace) with `install` and [verify the result](#проверка--verification).

## Marketplace

**RU.** Только для копии, созданной `omarchy plugin add`. Для обновления кода выполните `omarchy plugin update alexbic.reactor-ai-router` **до** входа в каталог. Для смены профиля обновлять код не нужно. Войдите в каталог и выберите **одну** строку таблицы. `check` ничего не устанавливает. После успешной проверки `install` обновляет зависимости и панель, включает и перезапускает службу.

**EN.** Only for the checkout created by `omarchy plugin add`. To update the code, run `omarchy plugin update alexbic.reactor-ai-router` **before** entering the directory. A profile switch alone needs no code update. Enter the directory and choose **one** row. `check` installs nothing. After a successful check, `install` updates dependencies and the panel, enables the service and restarts it.

```sh
cd ~/.config/omarchy/plugins/alexbic.reactor-ai-router
```

| Цель / Goal | Проверка / Check | Применение / Apply |
|---|---|---|
| Сохранить профиль / Keep profile | `python3 -B ops/marketplace.py check` | `python3 -B ops/marketplace.py install` |
| Перейти на Local / Switch to Local | `python3 -B ops/marketplace.py check --local` | `python3 -B ops/marketplace.py install --local` |
| Перейти на Network / Switch to Network | `python3 -B ops/marketplace.py check --network` | `python3 -B ops/marketplace.py install --network` |

**RU.** Без сохранённого профиля по умолчанию выбирается Local. `--native` задаёт загрузчик при создании конфигурации, а не доступ. Смена профиля сохраняет настройки моделей и провайдеров. Local снимает сетевые привязки и с подтверждением Polkit удаляет только свой системный Helper. Переход с Local на Network устанавливает Helper через Polkit, но не открывает порт. Выберите VPN или HTTPS заново. При обновлении **Network → Network** после штатной остановки часть или все адреса могут восстановиться после повторной проверки. Сверьте каждый адрес.

**EN.** With no saved profile, the default is Local. `--native` selects a loader when creating the configuration, not an access profile. Switching profiles preserves model and provider settings. Local clears remote bindings and removes only this installation’s system Helper with Polkit approval. Switching from Local to Network installs the Helper through Polkit but opens no port. Select VPN or HTTPS again. During a **Network → Network** update, some or all addresses may return after a clean shutdown and successful revalidation. Verify each address.

### Прерывание или откат / Interruption or rollback

**RU.** После отказа в Polkit или ошибки [проверьте состояние](#проверка--verification) до повтора: служба может быть остановлена, Helper — остаться даже при Local. Сохраните каталог плагина. Для завершения выберите явную пару `check` и `install` выше; для очистки Helper с сохранением Reactor — пару `--local`. При конфликте юнита, команды или чужого Helper не обходите проверку. Не запускайте установщик от root и не удаляйте системные файлы вручную.

**EN.** After a declined Polkit prompt or failure, [check the state](#проверка--verification) before retrying: the service may be stopped and the Helper may remain even under Local. Keep the plugin checkout. To finish, use an explicit `check` and `install` pair above; to clean up the Helper while keeping Reactor, use the `--local` pair. Do not bypass a unit, command or foreign Helper conflict. Never run setup as root or delete system files by hand.

**RU.** Смена профиля не откатывает код. Для возврата к совместимой версии сначала перейдите на Local текущим установщиком, затем выполните `systemctl --user stop omarchy-reactor-ai-router.service`. Восстановите проверенную версию в том же каталоге плагина и следуйте её инструкции. Не возвращайте старое разрешение на запуск сети из `private/network.json` и не заменяйте новые данные старой копией целиком.

**EN.** Changing profiles does not roll back code. To revert to a compatible release, first switch to Local with the current installer, then run `systemctl --user stop omarchy-reactor-ai-router.service`. Restore the verified release in the same plugin directory and follow its instructions. Do not restore an old network restart grant from `private/network.json` or overwrite newer data with an entire backup.

### Удаление из каталога / Marketplace removal

**RU.** После проверки UFW выполните из каталога плагина **без флагов**:

**EN.** After reviewing UFW, run this **without flags** in the plugin directory:

```sh
python3 -B ops/marketplace.py remove
```

**RU.** `remove` останавливает и отключает службу этой установки, отзывает разрешение на восстановление сети, удаляет свой Helper через Polkit, юнит и только совпадающие ссылки команды и значков. Если установка прервалась до создания юнита, возможна очистка только подтверждённого Helper. Данные, ключи, медиа, веса, ссылки на модели и клон Agents остаются. При ошибке сохраните каталог, проверьте состояние и устраните причину. Если отменили удаление Helper в Polkit, для завершения повторите `remove`, не `install`. Только после успеха восстановите Agents по разделу ниже и из домашнего каталога выполните [последний шаг](../README.md#removal): `omarchy plugin remove alexbic.reactor-ai-router`.

**EN.** `remove` stops and disables the matching service, revokes network restart permission and removes its own Helper through Polkit, the user unit and only matching CLI and icon links. If setup failed before creating the unit, it can clean up a verified Helper alone. Data, keys, media, weights, model links and the Agents clone remain. On failure, keep the checkout, check the state and resolve the error. If you cancelled Helper removal in Polkit, rerun `remove`, not `install`, to finish. Only after success, restore Agents below and run the [final step](../README.md#removal) from your home directory: `omarchy plugin remove alexbic.reactor-ai-router`.

## Обновление нативной установки

**Manual installation: update or restore.**

**RU.** Только для отдельной ручной установки, из её корня. Не используйте `marketplace.py`. Если открыт [старый LAN-доступ](#legacy-lan), сначала закройте его по инструкции выше. Перед заменой файлов остановите только службу этой установки, если ещё не остановили:

**EN.** Only for a separate manual installation, from its root. Do not use `marketplace.py`. Close any [legacy LAN access](#legacy-lan) as described above. Before replacing files, stop only this installation’s service if it is still running:

```sh
systemctl --user stop omarchy-reactor-ai-router.service
```

**RU.** Для обновления чистой рабочей копии с настроенной веткой выполните блок ниже. **Для отката пропустите его:** восстановите совместимые код, окружение, движки и необходимые настройки из копии, сохранив новые данные и ключи. Не восстанавливайте `private/network.json` из архива.

**EN.** For an update on a clean checkout with a tracking branch, run the block below. **Skip it for rollback:** restore compatible code, environment, engines and required settings from backup, preserving newer data and keys. Do not restore `private/network.json` from an archive.

```sh
git pull --ff-only
.venv/bin/python -m pip install -r requirements.txt
```

**RU.** Сверьте установленный [юнит](omarchy-reactor-ai-router.service), его переопределения и ссылку `~/.local/bin/reactorctl` с путями восстановленной или обновлённой копии. При изменении юнита обновите его с учётом своих путей. Дождитесь готовности службы перед `reactorctl models`. Установка изменённой панели перезапускает оболочку.

**EN.** Check the installed [unit](omarchy-reactor-ai-router.service), overrides and `~/.local/bin/reactorctl` link against the restored or updated paths. If the unit changed, update the installed copy while keeping your paths. Wait for readiness before `reactorctl models`. Installing a changed panel restarts the shell.

```sh
python3 -B ops/agents_panel.py check
systemctl --user daemon-reload
systemctl --user start omarchy-reactor-ai-router.service
reactorctl models
python3 -B ops/agents_panel.py install
```

**RU.** Для вывода ручной установки из эксплуатации вместо обновления выполните `systemctl --user disable --now omarchy-reactor-ai-router.service` только после проверки принадлежности службы. Это не удаляет файлы. Отключите панель ниже. Отдельно разберите свой юнит, ссылки и исходники с данными. Установленный вручную Helper обслуживает его администратор.

**EN.** To retire a manual installation instead of updating it, verify service ownership first, then run `systemctl --user disable --now omarchy-reactor-ai-router.service`. This does not delete files. Disable the panel below. Review your unit, links and checkout containing the data separately. A manually installed Helper is the responsibility of its administrator.

## Возврат панели / Restore Agents

**RU.** Если неисправна только панель, службу откатывать не нужно. Если клон Agents существовал до Reactor, восстановите собственную копию вместо его отключения. Только для клона, созданного установщиком, верните штатный виджет:

**EN.** A panel-only issue needs no service rollback. If the Agents clone predates Reactor, restore your backup instead of disabling it. Only for a clone created by the installer, return to the built-in widget:

```sh
omarchy plugin disable "$USER.agents"
omarchy plugin enable omarchy.agents
```

**RU.** Для отключения только панели настроек Reactor выполните `omarchy plugin disable alexbic.reactor-ai-router`. Это не останавливает службу и не закрывает API. Проверьте, что Agents доступен.

**EN.** To disable just the Reactor settings panel, run `omarchy plugin disable alexbic.reactor-ai-router`. This does not stop the service or close the API. Verify that Agents is available.

## Проверка / Verification

**RU.** Проверьте пользовательскую службу, системные юниты Helper и порты. Подставьте свои `port` и `networkPort`, если изменили значения по умолчанию.

**EN.** Check the user service, system Helper units and ports. Substitute your `port` and `networkPort` if you changed the defaults.

```sh
systemctl --user show -p LoadState -p ActiveState -p UnitFileState omarchy-reactor-ai-router.service
systemctl --user list-unit-files '*reactor*'
systemctl list-unit-files 'reactor-network-helper.*' 'reactor-zt-status*'
systemctl list-units --all 'reactor-network-helper.*' 'reactor-zt-status*'
ss -ltn '( sport = :19480 or sport = :19482 )'
```

| Состояние / State | Ожидаемый результат / Expected result |
|---|---|
| Local | Служба активна, только `127.0.0.1:19480`, своего Helper нет. / Service active, only `127.0.0.1:19480`, no managed Helper. |
| Network | `reactor-network-helper.socket` активен, `reactorctl network-info` сообщает `helper: ready`. До выбора маршрута открыт только локальный API. / Main socket active, `reactorctl network-info` reports `helper: ready`. Only the local API listens until a route is selected. |
| После `remove` / After `remove` | Нет юнита пользователя, управляемых юнитов Helper или портов Reactor. Отсутствующий юнит — нормальный результат. / No user unit, managed Helper units or Reactor listeners. A missing unit is expected. |

**RU.** Только при работающей службе: проверьте профиль и фактический режим без вывода ключей и адресов. `network local` означает, что Helper предусмотрен, но удалённый API закрыт. `local local` — профиль Local.

**EN.** Only while the service is running: check the profile and active mode without printing keys or addresses. `network local` means the profile includes the Helper but the remote API is closed. `local local` means the Local profile.

```sh
reactorctl status | python3 -c 'import json,sys; s=json.load(sys.stdin); print(s["accessProfile"], s["network"]["mode"])'
```

**RU.** В Network `reactor-network-helper.service` запускается по обращению к сокету. `reactor-zt-status.socket` зависит от наличия `zerotier-cli`, а `reactor-zt-status@.service` — шаблон кратковременных задач, не вторая постоянная служба. Не включайте их отдельно. При неожиданном активном юните выясните, кому он принадлежит. После обновления или отката проверьте `reactorctl models`, [локальный запрос](../README.md#локальный-режим-и-конфиденциальность) и, если требуется, [доступ со второго устройства](../docs/REMOTE_ACCESS.md#проверка-на-стенде).

**EN.** In Network, the socket starts `reactor-network-helper.service` on demand. `reactor-zt-status.socket` depends on `zerotier-cli`; `reactor-zt-status@.service` is a short-lived task template, not another permanent service. Do not enable them separately. Identify the owner of any unexpected active unit. After updating or restoring, check `reactorctl models`, a [local request](../README.md#локальный-режим-и-конфиденциальность) and, if needed, [access from another device](../docs/REMOTE_ACCESS.md#english-summary).

## Переход с Docker / Migrating from Docker

**RU.** Возврат нативной версии не требует старых контейнеров. Перед выводом старого проекта из эксплуатации сохраните тома, подключённые каталоги и рабочие деревья. Проверьте, что окружения Python, движки и ссылки на модели не зависят от старого пути. Для переноса описаний JEV сначала просмотрите совпадения по [инструкции импорта](../README.md#адрес-и-настройки-auto-в-виджете). После завершения запросов отключите только старый автозапуск и таймеры. Не запускайте два диспетчера на одной GPU. Проверьте после перезапуска каталог, ручной выбор, AUTO и нужные API без старого проекта. Сохраните общие образы, тома и другие проекты.

**EN.** Rolling back a native release does not require the old containers. Before retiring the old project, back up volumes, bind mounts and working trees. Check that Python environments, engines and model links do not depend on the old path. For JEV descriptions, preview matches using the [import instructions](../README.md#адрес-и-настройки-auto-в-виджете). After requests finish, disable only the old project’s autostart and timers. Do not run two model managers on the same GPU. After a restart, verify the catalog, manual selection, AUTO and required APIs without the old project. Keep shared images, volumes and unrelated projects.
