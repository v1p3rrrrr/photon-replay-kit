# photon-replay-kit — подробная инструкция (RU)

Настольный тестовый стенд для [PhotonCamera](https://github.com/eszdman/PhotonCamera):
скармливаешь `burst.zip`, сохранённый камерой, — получаешь слитый `.dng` и
готовый `.jpg`, посчитанные **настоящим нативным пайплайном** PhotonCamera
(тот же Vulkan-мердж ESD4D и пост-обработка, что на телефоне), собранным под
десктоп. Крути параметры — сравнивай результат, телефон не нужен.

## 1. Установка на Windows (через WSL2)

Всё ставится внутрь WSL2 — на самой Windows меняется только WSL. Драйвер
NVIDIA уже стоит, CUDA/Android Studio не нужны.

### Быстрый путь (~10 минут, без компиляции)

1. PowerShell (от администратора): `wsl --install -d Ubuntu-24.04`,
   перезагрузка, создать пользователя Ubuntu.
2. В Ubuntu:
   ```bash
   sudo apt-get install -y git
   git clone https://github.com/v1p3rrrrr/photon-replay-kit
   cd photon-replay-kit
   ```
3. Скачай готовые бинарники: GitHub → этот репозиторий → **Actions** →
   последний зелёный запуск **build-binaries** → внизу **Artifacts** →
   `photon-replay-binaries-linux-x64` (zip). Если artifacts просрочились —
   «Run workflow», минут через 10 появятся свежие.
4. Там же в Ubuntu (путь к «Загрузкам» Windows, подставь своё имя):
   ```bash
   ./setup_quick.sh /mnt/c/Users/<имя>/Downloads/photon-replay-binaries-linux-x64.zip
   ```
   Скрипт поставит runtime-пакеты (Vulkan/lavapipe, libomp, python-venv),
   распакует бинарники в `build/esd4d/` и прогонит синтетический тест.

### Полная локальная сборка (для доработки C++-кода пайплайна)

Нужна, только если хочешь править исходники PhotonCamera или у тебя нет
доступа к artifacts:
```bash
./install_wsl.sh
```
Скрипт поставит ~10 apt-пакетов, склонирует PhotonCamera (фиксированный
коммит) и ncnn, соберёт `esd4d_burst` и `post_replay`, создаст `.venv` и
прогонит тот же end-to-end тест (~25–40 минут).

Про видеокарту: драйвер NVIDIA в WSL2 отдаёт только CUDA, а пайплайн написан
под Vulkan — поэтому расчёт идёт на программном устройстве lavapipe (CPU).
Математика та же, но полный 12-Мп бёрст займёт минуты. Пост-обработку можно
пересчитывать на уже слитом RAW за секунды (`--keep-intermediate`).

## 2. Как взять burst с телефона

В настройках камеры включи сохранение burst-архива, сделай кадр, забери
`<имя>.zip` из DCIM (`adb pull /sdcard/DCIM/Camera/<имя>.zip` или через
проводник). Внутри — кадры `<имя>_f00.dng ... _fNN.dng` с полной калибровкой.

## 3. Прогон и настройка

```bash
.venv/bin/python replay_burst.py IMG_20261207_120000.zip -o out

# сравнение двух настроек мерджа:
.venv/bin/python replay_burst.py shot.zip -o out_a --merge-strength -1.0
.venv/bin/python replay_burst.py shot.zip -o out_b --merge-strength 0.5

# ручки прямо из Tunables.hpp (см. tunables_example.txt):
.venv/bin/python replay_burst.py shot.zip -o out --tunables tunables_example.txt

# зафиксировать модель шума вместо адаптивной оценки:
.venv/bin/python replay_burst.py shot.zip -o out --noise 0.28 6.3
```

Выход: `<имя>_replay.dng` (white level 65535 — формат stacked raw телефона),
`<имя>_replay.jpg`, при `--gainmap` ещё `..._gain.png`, и `..._report.json`
с параметрами, таймингами и применённой моделью шума.

Главные опции: `--motion off|pyramid|refineNet|lk` (выравниватель),
`--tone curve|new|off`, `--rotation`, `--cfa 0..3` (0=RGGB),
`--noise-profile-occurrence` (если в архиве задублирован тег NoiseProfile),
`--fixed-noise`, `--gainmap`, `--keep-intermediate`. Полный список: `--help`.

### Панель настроек (без консоли)

Если не хочется набивать флаги руками — в ките есть локальная веб-панель
(на русском, без дополнительных пакетов):

```bash
.venv/bin/python replay_gui.py
```

Дальше открой в браузере Windows адрес <http://localhost:8787> (WSL2
пробрасывает localhost сам). Панель: находит burst-архивы в папке кита и в
Downloads (и Windows, и WSL), показывает каждую опцию отдельным
переключателем с подписью вида «--motion», гонит пайплайн с живым журналом,
показывает готовый JPG и печатает точную консольную команду, эквивалентную
нажатым галочкам — удобно как шпаргалка по `--help`. Один прогон за раз,
результаты как обычно лежат в папке вывода.

## 4. Отличия от телефона (честный список)

- Не повторяется выбор кадров по сенсору/гиро: reference всегда `f00`
  (в архиве нет траекторий гиро), lens shading считается единичным.
- `--motion pyramid` — встроенный выравниватель; Halide-выравниватель требует
  Halide SDK 21 (`-DHALIDE_ROOT=...` при cmake, потом `--motion halide`).
- Адаптивное хранилище шума (память между кадрами на устройстве) не
  воспроизводится: шум каждый раз оценивается по бёрсту или задаётся `--noise`.
- Побайтового совпадения JPG с телефоном не будет (другой энкодер);
  RAW-мердж численно сопоставим.

## 5. Доработка самого пайплайна

`PhotonCamera/` — обычный клон с фиксированным коммитом, поверх которого
накладывается один маленький патч `patches/post_replay_args.patch`
(даёт `post_replay` флаги `--cfa`/`--pref`; без него upstream жёстко
зашивает BGGR и у RGGB-сенсоров меняет местами красный и синий).
Правишь C++ в `PhotonCamera/app/src/main/cpp/`, пересобираешь
`cmake --build build/esd4d --target esd4d_burst post_replay`, прогоняешь
заново. Свои правки коммить или стэшь перед повторным запуском
`install_wsl.sh` — он делает `checkout -f` и заново накатывает патч.
Чтобы опубликовать изменения — форкни PhotonCamera, запушь ветку и
поменяй `PHOTON_SHA` в `install_wsl.sh` и `.github/workflows/build.yml`.

## 6. Обновление стенда при апдейте PhotonCamera

Кит зафиксирован на проверенном коммите (`e6a3c22…`). Если разработчик
камеры обновил пайплайн:

1. Возьми нужный коммит: github.com/eszdman/PhotonCamera → Commits →
   кнопка «Copy» у коммита (нужен **полный** SHA).
2. Пробуем без правки файлов:
   ```bash
   PHOTON_SHA=<полный-sha> ./install_wsl.sh
   ```
   Скрипт перепроверит исходники, пересоберёт и прогонит самотест
   (ncnn кэшируется — это минуты, а не полчаса).
3. Если самотест прошёл и реальные бёрсты выглядят правильно — закрепи:
   поменяй значение `PHOTON_SHA` по умолчанию в `install_wsl.sh` **и** ту же
   переменную в `.github/workflows/build.yml`, закоммить, запушь — CI
   проверит обновление ещё и на чистой машине.
4. Если на новом коммите сборка сломалась — просто запусти `./install_wsl.sh`
   без переменной: вернётся проверенный коммит, тупика не бывает.

## 7. Публикация на GitHub

1. `git add` / `git commit` работают только с локальной копией — сам GitHub
   ничего не создаёт. Дальше три пути:
   - **VS Code**: панель Source Control → кнопка **Publish Branch** — VS Code
     сам создаст репо (имя по умолчанию — имя папки, `photon-replay-kit`;
     выбери *Public*, чтобы минуты Actions были бесплатны без лимитов) и
     запушит;
   - **веб**: github.com → New repository → имя, **без** галочек
     «Add README/.gitignore/license» (всё уже в ките), затем
     `git remote add origin https://github.com/<логин>/photon-replay-kit.git`,
     `git branch -M main`, `git push -u origin main`;
   - **GitHub CLI**: `gh repo create photon-replay-kit --public --source=. --push`.
2. Никакой отдельной регистрации для Actions не нужно: файл
   `.github/workflows/build.yml` уже в ките — первый push запустит сборку,
   бинарники появятся во вкладке Actions → Artifacts.
3. Реальные burst-архивы не коммить (EXIF: серийники, иногда GPS) —
   `.gitignore` уже исключает `*.zip`/`*.dng`; для тестов используй
   `make_test_burst.py`.

## 8. Переводы строк (Windows)

Предупреждения `LF will be replaced by CRLF` при `git add` на Windows —
норма (Git для Windows хранит LF, а при checkout конвертирует в CRLF), на
`.md`/`.py`/`.yml` это не влияет. Единственное опасное место — `install_wsl.sh`:
с CRLF bash внутри WSL падает на каждой строке (`$'\r': command not found`).
Файл `.gitattributes` из кита (`* text=auto eol=lf`) закрепляет LF для всего
репо — предупреждения исчезают, скрипт защищён. Если CRLF всё же попал в
скрипт: `sed -i 's/\r$//' install_wsl.sh`.
