# 16. Восстановление рабочего окружения на новом ПК

> Проверено на Windows 11, Python 3.15.2 для приложения и Python 3.12.15
> для Mortal-S42. Проект можно запустить без Docker и без прав
> администратора; исследовательский S42-пайплайн требует отдельного окружения.

## 16.1. Что нужно заранее

| Компонент | Нужен для | Примечание |
|---|---|---|
| Git | получение репозитория | `git --version` |
| Python 3.12+ | `release/start.bat`, сервер, тесты | в этом дереве проверен 3.15.2; `python` должен быть в `PATH` |
| Python 3.12 отдельно | Mortal-S42 | версия 3.15 для S42 не подходит |
| NVIDIA GPU + драйвер | быстрый batch-прогон S42 | опционально; CPU тоже работает |
| Rust 1.98+ + GNU-линкер | `libriichi`, `tools/mjs_to_mjai_lite` | опционально; нужен только для сборки |
| MinGW-w64 GCC | линковка Rust на Windows | portable-сборка лежит вне Git |
| диск | логи и sidecar’ы | базовое приложение маленькое; `datasets/` может занимать сотни ГБ |

Node.js, Docker и Visual Studio для базового приложения **не нужны**.
Все команды ниже выполняются из корня проекта, если не указано иное.

## 16.2. Базовое приложение Branch Lab

```bat
git clone https://github.com/Makrel/riichi-branch-lab.git
cd riichi-branch-lab
release\start.bat
```

`release\start.bat`:

1. создаёт `release\.venv`, если его нет или в нём нет `pyriichi`/`mahjong`;
2. ставит `release\requirements.txt`;
3. запускает `server.py` на `http://127.0.0.1:8877` и открывает браузер.

Если `python` не находится в `PATH`, создайте окружение вручную:

```bat
cd release
python -m venv .venv
.venv\Scripts\python.exe -m pip install --upgrade pip
.venv\Scripts\python.exe -m pip install -r requirements.txt
.venv\Scripts\python.exe server.py --port 8877
```

Второй экземпляр на том же порту завершится сообщением «уже запущен».
Для другого порта:

```bat
.venv\Scripts\python.exe server.py --port 8878
```

Проверка исходников без запуска сервера:

```bat
.venv\Scripts\python.exe -m unittest discover -s tests
```

На рабочем дереве сейчас **146 тестов, 3 пропуска, OK**. В чистом клоне
часть интеграционных тестов пропускается: для них нужны локальные логи,
которых нет в Git.

## 16.3. Данные, которые в Git не входят

Следующие каталоги исключены намеренно и должны восстанавливаться из
резервной копии или повторной загрузки:

| Путь | Что там | Как восстановить |
|---|---|---|
| `release/games/` | Tenhou `.mjlog` и импортированные MJS-логи | скопировать свои логи сюда; MJS-реплей импортировать через UI/userscript |
| `release/mortal-reviews/` | sidecar’ы S42 с Q по решениям | сгенерировать `tools/mortal_export.py` или скопировать локальный backup |
| `datasets/` | веса S42, исходники runtime, архивы amae, индексы | скачать/скопировать по инструкциям `docs/08` и `docs/15` |
| `research/`, `_research/`, `subagent-results/`, `inputs/` | исследования, первоисточники, 3D-ассеты | восстановить только при необходимости |

Сырые логи Tenhou/Mahjong Soul и sidecar’ы содержат данные игроков:
**не добавляйте их в Git и не публикуйте**. Для S42 можно указать другой
каталог sidecar’ов:

```bat
set RIICHI_MORTAL_REVIEWS=D:\riichi-data\mortal-reviews
release\start.bat
```

## 16.4. Mortal-S42 (исследовательский пайплайн)

Нужен только для генерации Q-sidecar’ов и профиля с Mortal-reference.
Базовому Branch Lab он не требуется.

### 16.4.1. Отдельное окружение Python 3.12

Используйте отдельный venv, не `release\.venv`:

```bat
uv python install 3.12
cd datasets\mortal-s42-src
uv venv .venv --python 3.12
uv pip install --python .venv\Scripts\python.exe -r requirements.txt
uv pip install --python .venv\Scripts\python.exe zstandard pyriichi==0.1.1 mahjong==2.3.0
```

Если `uv` не установлен, установите Python 3.12 обычным способом и создайте
venv через `python -m venv`. Для CUDA поставьте колесо PyTorch под вашу
CUDA (в этом дереве использовался `torch 2.14.1+cu130`); для CPU достаточно
обычного `torch`.

### 16.4.2. Веса и runtime

Скопируйте/скачайте:

- `datasets/mortal-s42/weights/s42-inference.pth` — 43 670 035 байт,
  SHA-256 `e5f6955b6f19007fd65315e53291b36994493046bc118b991b959e9dc596d660`;
- исходники `haor/Mortal-S42` в `datasets/mortal-s42-src`.

Сборка `libriichi` без Docker/Visual Studio (Rust GNU + MinGW):

```bat
cd datasets\mortal-s42-src
cargo build --release -p libriichi --no-default-features --features pymod
copy riichi.dll libriichi.cp312-win_amd64.pyd
```

В локальном снапшоте пришлось убрать отсутствующий `exe-wrapper` и
отключить `mimalloc`; подробности и альтернативы (Docker/WSL2/VS Build
Tools) — в `docs/08-mortal-integration.md`, §8.3.2.

Проверка:

```bat
.venv\Scripts\python.exe inference.py --smoke --device cpu
.venv\Scripts\python.exe inference.py --smoke --device cuda
```

CUDA-проверка нужна только при наличии GPU. Одиночный GPU-вызов медленнее
CPU; ускорение появляется на batch-прогоне.

### 16.4.3. Сборка конвертера amae → MJAI

`tools/mjs_to_mjai_lite` — отдельный минимальный Rust-крейт (Apache-2.0):

```bat
cd tools\mjs_to_mjai_lite
cargo build --release
cd ..\..
```

`target/` исключён из Git. Конвертер нужен только для `recordData` из
amae-архивов; готовые `.mjlog` можно положить в `release/games/` напрямую.

### 16.4.4. Live-ветки текущего хода

Для кнопки «Mortal live» сервер сам запускает persistent worker S42:

```bat
set RIICHI_MORTAL_DEVICE=cuda
release\start.bat
```

Если пути отличаются от стандартных:

```bat
set RIICHI_MORTAL_PYTHON=D:\mortal\.venv\Scripts\python.exe
set RIICHI_MORTAL_WORKER=D:\tools\mortal_branch_worker.py
```

Worker держит модель загруженной; первый live-запрос включает загрузку
(~3 с), повторные запросы на том же кадре кэшируются на сервере. Для
14 текущих сбросов он синтезирует короткий MJAI-tail и возвращает Q
следующего игрока; call-окна возвращают Q пас/объявления. Worker не
заменяет offline-sidecar и пока не поддерживает произвольный путь ветки.

## 16.5. Проверка полного окружения

1. Запустить `release\start.bat`, открыть `http://127.0.0.1:8877`.
2. Положить один `.mjlog` в `release/games/` (или импортировать MJS-реплей)
   и открыть его в UI.
3. Прогнать тесты:

```bat
release\.venv\Scripts\python.exe -m unittest discover -s tests
```

4. Для S42 — один sidecar и отчёт:

```bat
datasets\mortal-s42-src\.venv\Scripts\python.exe tools\mortal_export.py ^
  --runtime datasets\mortal-s42-src ^
  --game release\games\YOUR_GAME.mjlog ^
  --out-dir release\mortal-reviews --device cpu
```

5. Для amae-пилота:

```bat
python tools\amae_recorddata_convert.py --pilot datasets\amae-koromo\pilot --force
datasets\mortal-s42-src\.venv\Scripts\python.exe tools\mortal_export.py ^
  --runtime datasets\mortal-s42-src ^
  --game-dir datasets\amae-koromo\pilot\mjlog ^
  --out-dir datasets\amae-koromo\pilot\sidecars --device cpu --workers 8
python tools\amae_pilot_report.py --pilot datasets\amae-koromo\pilot
python tools\mortal_calibrate.py --pilot datasets\amae-koromo\pilot ^
  --out datasets\amae-koromo\pilot\calibration.json
```

## 16.6. Частые проблемы

| Симптом | Причина и решение |
|---|---|
| `python` не найден | добавьте Python в `PATH` или создайте venv вручную командами из 16.2 |
| `ModuleNotFoundError: pyriichi` | запущен системный Python, а не `release\.venv\Scripts\python.exe`; переустановите `release\requirements.txt` |
| Сервер не стартует на 8877 | порт занят; используйте `--port 8878` |
| `start.bat` удалил `.venv` | venv был скопирован с другого ПК; это ожидаемо, зависимости переустанавливаются |
| S42 падает на Python 3.15 | S42 требует отдельный Python 3.12; используйте `datasets\mortal-s42-src\.venv\Scripts\python.exe` |
| Нет `libriichi` / `.pyd` | соберите runtime и скопируйте `riichi.dll` → `libriichi.cp312-win_amd64.pyd` |
| Нет `gcc`/`link.exe` при сборке Rust | добавьте portable MinGW `bin` в `PATH` или установите Build Tools |
| Нет логов в UI | `release/games/` пуст: логи не входят в Git, добавьте свои |
| Нет sidecar’ов в профиле | проверьте `RIICHI_MORTAL_REVIEWS` и наличие `mortal-reviews/*.json` |
| `hf_tree.json` появляется в `git status` | файл уже добавлен в `.gitignore`; удалите его из индекса, если он был staged ранее |

## 16.7. Минимальный чек-лист нового ПК

- [ ] Установлены Git и Python 3.12+.
- [ ] `git clone` выполнен.
- [ ] `release\start.bat` открывает Branch Lab.
- [ ] Тесты проходят.
- [ ] Логи/данные восстановлены из backup (если нужны).
- [ ] Для Mortal: Python 3.12 venv, веса, `libriichi`, smoke CPU/CUDA.
- [ ] Для amae: собран `tools/mjs_to_mjai_lite`, есть архивы в `datasets/`.
- [ ] Сырые логи и sidecar’ы не добавлены в Git.