# photon-replay-kit

Обрабатывает burst-архив из приложения [PhotonCamera](https://github.com/eszdman/PhotonCamera)
(`<имя>.zip` в DCIM/Camera) на компьютере **тем же пайплайном, что и камера на
телефоне**. Результат — слитый RAW `<имя>_replay.dng` и готовый `<имя>_replay.jpg`.
Телефон не нужен: скармливаете архив, крутите настройки, сравниваете.

Подробности (все опции, отличия от телефона, доработка пайплайна):
[docs/README_RU.md](docs/README_RU.md) · [English docs](docs/README_EN.md)

## Установка — Windows, один раз, ~10 минут

1. **PowerShell от администратора:**
   ```
   wsl --install -d Ubuntu-24.04
   ```
   Компьютер перезагрузится, создайте пользователя Ubuntu (пароль любой, запомните его).

2. **В Ubuntu** (оконное приложение Ubuntu появляется в меню Пуск):
   ```
   sudo apt-get install -y git
   git clone https://github.com/v1p3rrrrr/photon-replay-kit
   cd photon-replay-kit
   ```

3. **Скачать готовые бинарники** (ничего не компилируем): на GitHub откройте
   свой репозиторий → вкладка **Actions** → верхний зелёный запуск
   **build-binaries** → внизу страницы раздел **Artifacts** → скачайте
   `photon-replay-binaries-linux-x64` (zip попадёт в «Загрузки» Windows).
   *Если раздел пуст или архив просрочился: кнопка «Run workflow» справа —
   через ~10 минут появятся свежие.*

4. **Там же в Ubuntu** (подставьте своё имя пользователя Windows):
   ```
   ./setup_quick.sh /mnt/c/Users/ИМЯ/Downloads/photon-replay-binaries-linux-x64.zip
   ```
   Скрипт поставит недостающие пакеты и сам прогонит тестовый бёрст.
   Строка `ок: пайплайн работает` = всё готово.

## Использование

Положите burst.zip в «Загрузки» и:

```
.venv/bin/python replay_gui.py
```

Откройте в браузере Windows <http://localhost:8787> — панель со всеми
настройками, сама находит архивы, показывает результат и журнал.

Либо консольно:

```
.venv/bin/python replay_burst.py /mnt/c/Users/ИМЯ/Downloads/IMG_xxx.zip -o out
```

Результат появится в папке `out` внутри photon-replay-kit (из Windows она
видна как `\\wsl$\Ubuntu-24.04\home\<пользователь>\photon-replay-kit\out`).

## Частые вопросы

**Зачем тогда `./install_wsl.sh` на 25–40 минут?**
Это полная сборка из исходников. Нужна только если хотите править C++-код
пайплайна — или если бинарников из Actions нет под рукой. Обычному
пользователю хватит шагов выше.

**Почему обработка занимает минуты?**
В WSL2 пайплайн считает на процессоре. Сам пайплайн идентичен телефонному,
разница только во времени.

**Как обновить, когда PhotonCamera обновится?**
Скопировать SHA нового коммита (github.com/eszdman/PhotonCamera → Commits) и:
```
PHOTON_SHA=<sha> ./install_wsl.sh
```
Подробнее — в [docs/README_RU.md](docs/README_RU.md).
