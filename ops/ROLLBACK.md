# Возврат на старый Reactor

На 17 декабря 2026 года три контейнера сохранены в состоянии `exited` с политикой `unless-stopped`. Старый таймер обновления mTLS отключён, так как может снова запускать Agent и Gateway. Старая версия принимала входящие подключения на всех интерфейсах по порту 11000. Возврат снова откроет этот порт. После длительного простоя проверьте сроки сертификатов. Снимок облачной авторизации старого шлюза истёк 14 декабря. Возврат сам по себе не восстановит облачный доступ.

Следующие команды предназначены только для намеренного отката на этой машине. Сначала завершить текущие запросы. Не оставлять два диспетчера на одних GPU.

```bash
reactorctl status
systemctl --user disable --now omarchy-reactor-ai-router.service
docker start reactor-node-local-runtime-1
docker start reactor-node-local-agent-1
docker start reactor-node-local-gateway-1
docker inspect --format '{{.Name}} {{.State.Status}}' reactor-node-local-runtime-1 reactor-node-local-agent-1 reactor-node-local-gateway-1
systemctl --user enable --now reactor-mtls-renew.timer
omarchy plugin disable "$USER.agents"
omarchy plugin disable io.github.alexbic.reactor-ai-router
```

Убедитесь, что клиенты используют старый адрес и подходящий ключ. `running` означает запуск процесса. Отдельно проверить ответ API и генерацию. До включения плагина сохранён `private/shell.before.json`. Восстановление всего файла перезапишет более поздние изменения других виджетов. Обычно достаточно отключения плагина.

Для повторного перехода на нативный вариант дождитесь окончания запросов в старом контуре и завершения обновления сертификатов.

```bash
systemctl --user disable --now reactor-mtls-renew.timer
docker stop --timeout 35 reactor-node-local-gateway-1
docker stop --timeout 35 reactor-node-local-agent-1
docker stop --timeout 35 reactor-node-local-runtime-1
systemctl --user enable --now omarchy-reactor-ai-router.service
python3 ~/Projects/omarchy-reactor-ai-router/ops/agents_panel.py install
reactorctl models
```

Старые файлы, образы, сертификаты, Git и worktree не удалялись. Не применять `docker compose down` для переключения.
