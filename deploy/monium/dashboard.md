# Nevidimy · production

Шаблон для одной VM и одного процесса бота в рабочем пространстве.
Если источников несколько, добавьте фильтр по `host` во все запросы и правила
до загрузки. Убедитесь, что у каждой цели ровно один ряд `up` со значением 1.

## Графики

В Monium откройте «Метрики», выберите источник Prometheus и рабочее
пространство, куда пишет агент. Выполните запрос и нажмите «Добавить на
дашборд». Повторите для каждой строки на одном дашборде, начальный период 6 ч.
[Инструкция Monium](https://yandex.cloud/ru/docs/monium/operations/prometheus/querying/monitoring).

| Заголовок | PromQL |
| --- | --- |
| Сбор метрик по целям, 1 = доступна | `up{cluster="production",service="nevidimy",job=~"node\|agent-bot"}` |
| Redis и обработчики, 1 = исправны | `nevidimy_monitor_queue_healthy{cluster="production",service="nevidimy",job="agent-bot"}` |
| Старейшее неподтверждённое событие, с | `nevidimy_monitor_oldest_event_seconds{cluster="production",service="nevidimy",job="agent-bot"}` |
| Telegram, 1 = свежий сигнал опроса¹ | `nevidimy_monitor_telegram_healthy{cluster="production",service="nevidimy",job="agent-bot"}` |
| Доставка в Chatwoot за 60 с, % за сутки | `100 * (1 - nevidimy_monitor_delivery_missed_24h{service="nevidimy",cluster="production",job="agent-bot"} / (nevidimy_monitor_delivery_due_24h{service="nevidimy",cluster="production",job="agent-bot"} > 0))` |
| Срок доставки истёк без подтверждения, сейчас | `nevidimy_monitor_handoff_unconfirmed{service="nevidimy",cluster="production",job="agent-bot"}` |
| Нарушения доставки за сутки | `nevidimy_monitor_delivery_missed_24h{service="nevidimy",cluster="production",job="agent-bot"}` |
| Таймеры до сверки истории, включая просроченные² | `nevidimy_handoff_pending{cluster="production",service="nevidimy",job="agent-bot"}` |
| Просроченные передачи² | `nevidimy_handoff_overdue{cluster="production",service="nevidimy",job="agent-bot"}` |
| Возраст последней успешной проверки передач, с² | `time() - nevidimy_monitor_last_success_timestamp_seconds{cluster="production",service="nevidimy",job="agent-bot"}` |
| Доступно RAM, % | `100 * node_memory_MemAvailable_bytes{cluster="production",service="nevidimy",job="node"} / node_memory_MemTotal_bytes{cluster="production",service="nevidimy",job="node"}` |
| Доступно на /, % | `100 * node_filesystem_avail_bytes{cluster="production",service="nevidimy",job="node",mountpoint="/"} / node_filesystem_size_bytes{cluster="production",service="nevidimy",job="node",mountpoint="/"}` |
| Попытки обработки по исходу за 15 мин | `sum by (outcome) (increase(nevidimy_event_processing_duration_seconds_count{cluster="production",service="nevidimy",job="agent-bot"}[15m]))` |
| Запросы к Chatwoot по классу статуса за 15 мин | `sum by (status_class) (increase(nevidimy_chatwoot_api_request_duration_seconds_count{cluster="production",service="nevidimy",job="agent-bot"}[15m]))` |
| До записи первого ответа по кнопке, p95 за 15 мин, мс | `1000 * histogram_quantile(0.95, sum by (le) (rate(nevidimy_first_reply_created_seconds_bucket{cluster="production",service="nevidimy",job="agent-bot",kind="callback"}[15m])))` |
| До записи ответа по типу сообщения, p50, мс | `1000 * histogram_quantile(0.50, sum by (le, kind) (rate(nevidimy_first_reply_created_seconds_bucket{cluster="production",service="nevidimy",job="agent-bot"}[15m])))` |
| До записи ответа на текст, p95, мс | `1000 * histogram_quantile(0.95, sum by (le) (rate(nevidimy_first_reply_created_seconds_bucket{cluster="production",service="nevidimy",job="agent-bot",kind="text"}[15m])))` |
| Размер выборки ответов за 15 мин | `sum(increase(nevidimy_first_reply_created_seconds_count{cluster="production",service="nevidimy",job="agent-bot",kind="callback"}[15m]))` |

¹ Только при включённой проверке Telegram. Сигнал опроса не подтверждает доставку.
² Только при включённой проверке SLA. Если проверка ещё не прошла успешно
или данные старше 180 с, счётчикам передач доверять нельзя.
Время до записи ответа отсчитывается с начала обработки, без доставки.
Без событий оставьте пропуски на графиках. Количества по `increase` оценочные.

Для VM в Yandex Compute Cloud добавьте графики из источника Monium в каталоге
VM. Замените `VM_ID` фактическим идентификатором. [Единицы и метки](https://yandex.cloud/ru/docs/compute/metrics).

| Заголовок | Запрос Monium |
| --- | --- |
| CPU, % | `cpu_usage{service="compute",resource_id="VM_ID"}` |
| Входящий трафик по интерфейсам, байт/с | `network_received_bytes{service="compute",resource_id="VM_ID"}` |
| Исходящий трафик по интерфейсам, байт/с | `network_sent_bytes{service="compute",resource_id="VM_ID"}` |

Для CPU создайте [пороговый алерт](https://yandex.cloud/ru/docs/monium/operations/alert/create-alert)
по этому же запросу. Начальный порог Warning — среднее выше 85% за 10 мин,
Alarm — выше 95%. При отсутствии данных выберите Alarm. Подключите канал для
обоих статусов и восстановления.

## Оповещения Prometheus

1. В Monium → «Поставка и хранение» → Prometheus откройте то же рабочее
   пространство. Проверьте поступление всех используемых метрик. Пороги в
   правилах — начальные настройки, скорректируйте их по фактической нагрузке.
2. На вкладке «Правила» загрузите [alerts.yml](alerts.yml). Для включённых
   проверок добавьте [alerts-telegram.yml](alerts-telegram.yml)¹ и
   [alerts-handoff.yml](alerts-handoff.yml)². При отключении проверки удалите
   соответствующий файл. Для обновления заменяйте существующий файл.
3. В отдельном пустом пространстве замените в копии
   [alerts-routing.example.yml](alerts-routing.example.yml) заглушку на имя
   настроенного канала из того же каталога. Загрузите копию на вкладке
   конфигурации Alertmanager. При действующей маршрутизации сначала скачайте
   конфигурацию и сохраните её правила и получателей. Проверьте, что новые
   алерты попадут к дежурным. Выберите канал, доступный при сбое Telegram.
4. На вкладке «Алерты» проверьте отсутствие ERROR. Для проверки доставки
   в согласованном тестовом пространстве с отдельным каналом загрузите копию
   одного правила с уникальным именем и выражением `vector(1)` без `for`.
   Дождитесь FIRING и уведомления. Удалите тестовый файл. Рабочие службы
   останавливать для проверки не требуется.

[Формат правил и маршрутизация в Monium](https://yandex.cloud/ru/docs/monium/operations/prometheus/alerting-rules).
