# 10. Mahjong Soul: ранги, комнаты и доступные архивы

> Проверено 2026-12-11. Полные отчёты:
> `subagent-results/20261211-mjs-lower-ranks/01-public-mjs-archives.md` и
> `02-mjs-ranks-and-tools.md`. Это не юридическая консультация.

## 10.1. Главный вывод

**Готового публичного архива MJS ниже Jade нет.** HF-датасет
`nikketryhard/tenhou-houou-mjai` содержит только **Jade (玉の間)** и
**Throne (王座の間)** — две верхние комнаты, а не низкие/средние.

Шкала 4P ranked MJS:

**Bronze 銅の間 → Silver 銀の間 → Gold 金の間 → Jade 玉の間 → Throne 王座の間.**

Важная поправка: **Jade = 玉の間**, а **Gold = 金の間**. В задании «Jade (金の間)»
было смешением двух комнат.

| Комната | EN | `mode_id` 4P | `mode_id` 3P | Допустимые ранги |
|---|---|---|---|---|
| 銅の間 | Bronze | 1, 2, 3 | 17, 18 | 初心 |
| 銀の間 | Silver | 4, 5, 6 | 19, 20 | 雀士 |
| 金の間 | Gold | 7, 8, 9 | 21, 22 | 雀杰+ |
| 玉の間 | Jade | 10, 11, 12 | 23, 24 | 雀豪+ |
| 王座の間 | Throne | 15, 16 | 25, 26 | 雀圣, 魂天 |

Внутри тройки различается длительность/режим (восток/юг), а не сила комнаты.
`RecordPlayerResult.rank` — это **место за столом 1..4**, а не ранг игрока.

## 10.2. Что есть публично

| Источник | Комнаты | Объём/даты | Формат | rank/player_id |
|---|---|---|---|---|
| HF `nikketryhard/tenhou-houou-mjai` | **Jade + Throne** | 2019–2026, десятки ГБ (jade + throne) | `.tar` → `.mjai.json.zst` | **Нет** |
| amae-koromo (`amae-koromo.sapk.ch`) | **Gold + Jade + Throne** | с 2019-08/11 | веб/API, UUID → protobuf | room/rank есть в API |
| HF/Kaggle/Zenodo/Figshare/IA | — | — | — | готовых MJS-логов Gold/Silver/Bronze не найдено |

- **Gold:** данные существуют у amae-koromo и скрейбятся `NikkeTryHard/tenhou-to-mjai`
  (`--room gold`, `--mode 9`), но **готового HF/Kaggle-датасета Gold нет**.
- **Silver/Bronze:** amae-koromo их **не индексирует**; публичных архивов нет.
- В MJAI-шардах `start_game` содержит только `names`, `kyoku_first`, `aka_flag`.
  **Нет room, rank, level, account_id, player_id.** Комната известна только из
  имени шарда (`majsoul-jade-*` / `majsoul-throne-*`).

## 10.3. Где rank/room всё-таки есть

В **raw protobuf** `RecordGame`, который отдаёт клиент/API:

- `config.category`: 1 friend, 2 ranked, 4 contest;
- `config.meta.mode_id` и `config.meta.room_id`: комната;
- `config.mode.mode`: режим/длительность;
- `accounts[].level.id` / `level.score`: ранг и рейтинг на момент игры;
- `accounts[].account_id`, `nickname`, `verified`;
- `result.players[].grading_score`: ΔPT.

То есть для ранговой аналитики нужно сохранять **raw protobuf** или sidecar
метаданных, а не только MJAI. В текущем импорте проекта MJS-парсер сохраняет
лишь `mode` East/South, а `dan/rate` ставит заглушки; комнату и ранг он не
извлекает.

## 10.4. Инструменты и ограничения

- `NikkeTryHard/tenhou-to-mjai`: `majsoul fetch-room --room throne|jade|gold`,
  `--mode 16/12/9`; discovery через amae-koromo; скачивание `.pb` требует
  MJS-аккаунт; конвертация в MJAI.
- `amae-koromo`: только Gold/Jade/Throne; кап 500 записей/запрос и 200
  реплеев/игрок; API сейчас отвечает `429 [x-cap-token-required]` — нужен ключ
  от SAPikachu, QPS ≈ 1; зеркало `5-data.amae-koromo.com`.
- `MajsoulPaipuAnalyzer`: умеет все комнаты, включая Bronze/Silver, но README
  предупреждает о **возможном бане аккаунта**; лимит клиента — 1000 реплеев.
- `mahjong_soul_api`: полный protobuf, но без enum комнат; нужна авторизация.
- `majsoul-naga` / `tensoul-py-ng`: конвертеры, room/rank не сохраняют.

## 10.5. Легальные варианты для проекта

1. **Jade + Throne из HF** — уже доступны; это верхняя часть шкалы. Годится
   как «сильные/очень сильные», но не как «новички».
2. **Gold** — либо попросить shards у автора `nikketryhard`, либо получить
   CAP-ключ amae и собрать самостоятельно с QPS ≈ 1; нужен MJS-аккаунт и
   готовность принять ToS-риск.
3. **Silver/Bronze** — только свои/добровольные реплеи через клиентские RPC
   (`fetchGameRecordList`, `fetchGameRecordsDetail`, `fetchGameRecord`) и
   конфиг `matchmode`/`level_definition`. Публичного архива нет.
4. **Tenhou как прокси нижних уровней** — но полных логов Tokujou/Joukyuu
   официально тоже нет массово (см. `docs/09`).
5. **Синтетика/self-play** Mortal — для гипотез о низких рангах, не для
   реального поведения новичков.

## 10.6. ToS и персональные данные

- Официальный текст MJS ToS получить не удалось (SPA-заглушки). Косвенные
  сигналы: amae — «fan site, reference only», CAP/429, просьба писать автору;
  `MajsoulPaipuAnalyzer` предупреждает о банах; Kanachan-мейнтейнер после
  юридической консультации не публикует свой датасет.
- `nickname`, `account_id`, `avatar_id`, `verified`, `level` — персональные
  данные. Локально хранить только свои/добровольные реплеи; не публиковать
  UUID и датасеты; при API-запросах — QPS ≈ 1 и разрешение автора.
- Публичный HF-датасет существует вопреки этой неопределённости; его условия
  («other», «as-is») не дают прав на сами MJS-логи.

## 10.7. Рекомендация

Для текущей цели проекта:

1. **Не считать Jade «низким рангом».** Это верхняя комната; для градиента
   силы используйте Jade vs Throne, а Gold — как средний слой, если удастся
   получить легально.
2. **Для Silver/Bronze** собирайте только свои/добровольные реплеи; публичного
   архива нет.
3. **Для любых MJS-логов** сохраняйте raw protobuf или sidecar с
   `mode_id`, `level.id`, `level.score`, `account_id`; MJAI-шарды для ранговой
   аналитики недостаточны.
4. **Перед массовым сбором** получить ключ amae/разрешение автора и
   юридическую оценку ToS; не использовать мульти-аккаунтный bulk-скрейпинг.

## 10.8. Что проверить вручную

- [ ] `LICENSE-DATA` в репозитории `NikkeTryHard/tenhou-to-mjai`.
- [ ] Официальные EN/JP названия комнат/рангов из клиента
      (`matchmode`, `level_definition`).
- [ ] Существование Bronze/Silver mode-id 1–6 на живых логах.
- [ ] Условия amae-ключа и допустимый QPS.
- [ ] Текст MJS ToS/EULA (не удалось получить автоматически).