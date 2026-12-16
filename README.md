# CallScribe

[![build](https://github.com/Mistxs/callscribe/actions/workflows/build.yml/badge.svg)](https://github.com/Mistxs/callscribe/actions/workflows/build.yml)

Меню-бар приложение для macOS и приложение для Linux (GTK): записывает звонок или экран, локально расшифровывает речь в текст и складывает результат в папку. Без облака, без отправки аудио наружу.

Готовая сборка для macOS: [Releases](https://github.com/Mistxs/callscribe/releases/latest). Linux-пакеты `.deb` публикуются туда же и в APT-репозиторий (см. [Установка на Linux](#установка-на-linux)).

## Что умеет

- **Запись звонка** — системный звук (то, что вы слышите в Zoom, Telegram, Meet, Slack и т. п.) плюс микрофон.
- **Запись экрана** — видео экрана (H.264) и системный звук плюс микрофон.
- **Локальная расшифровка** — GigaAM v3 (русский, рекомендуется) через [GigaSTT](https://github.com/ekhodzitsky/gigastt) или Whisper large-v3 через [WhisperKit](https://github.com/argmaxinc/WhisperKit). Русский язык по умолчанию.
- **Готовые файлы** — можно расшифровать уже записанное аудио или видео из меню, без новой записи.
- **Подписи спикеров** — системный звук и микрофон распознаются отдельно, поэтому в тексте есть «Собеседник» и «Вы» (имя можно поменять в настройках).
- **Автоматическая обработка** — после остановки запись сама превращается в `.txt`; при желании рядом сохраняется `.srt` с таймкодами.
- **Один файл для внешних сервисов** — обе дорожки (системный звук + микрофон) можно свести в один WAV.
- **Всё локально** — аудио, видео и текст не покидают компьютер. Модель скачивается один раз с Hugging Face.

## Требования (macOS)

- macOS 15 Sequoia или новее.
- Apple Silicon (M1/M2/M3/M4). Модель работает через Core ML / Neural Engine.
- 16 ГБ RAM желательно (large-v3 комфортно работает и на 8 ГБ, но при длинных записях запас памяти не помешает).
- ~1 ГБ свободного места на модель + место под записи.

## Установка (macOS)

```bash
cd ~/callscribe
make app          # собрать dist/CallScribe.app
make install      # скопировать в /Applications и запустить
```

Или без установки:

```bash
make run
```

При первом запуске в строке меню появится иконка waveform. Приложение не показывает иконку в Dock — это нормально.

### Разрешения macOS

При первом запуске записи macOS попросит разрешения. Их можно выдать заранее:

1. **Системные настройки → Конфиденциальность и безопасность → Запись экрана** — включить `CallScribe`.
2. **Системные настройки → Конфиденциальность и безопасность → Микрофон** — включить `CallScribe`.
3. Перезапустить приложение (кнопка есть в настройках CallScribe).

Если `CallScribe` ещё нет в списке — это нормально: macOS добавляет приложение только после первого запроса доступа. Установите его в `/Applications` (`make install`), откройте настройки CallScribe и нажмите **«Разрешить»** рядом с «Запись экрана» — появится системный запрос, после которого приложение окажется в списке. Если запрос не появился, нажмите **«+»** в разделе «Запись экрана и системного звука» и выберите `/Applications/CallScribe.app`.

Разрешение «Запись экрана» нужно и для видео, и для системного звука — так устроен ScreenCaptureKit. Без него macOS не отдаёт ни экран, ни звук из других приложений.

> Приложение подписано ad-hoc, но с постоянным designated requirement по bundle ID, поэтому после пересборки разрешение обычно сохраняется. Если macOS всё же попросит выдать его заново — просто повторите шаги выше. Для стабильных разрешений приложение должно запускаться из `/Applications`.

## Установка на Linux

Поддерживаются Ubuntu 22.04+ / 24.04+ и совместимые дистрибутивы (Debian 12+), архитектуры `amd64` и `arm64`.

### Из APT-репозитория (рекомендуется)

Пакет и все зависимости (FFmpeg, GStreamer с PipeWire/X11, GTK 3, утилиты PulseAudio/PipeWire, движки GigaAM и whisper.cpp) ставятся одной командой.

Подписанный репозиторий (если в проекте настроен ключ подписи, см. ниже):

```bash
sudo mkdir -p /etc/apt/keyrings
curl -fsSL https://mistxs.github.io/callscribe/apt/key.gpg | sudo tee /etc/apt/keyrings/callscribe.gpg >/dev/null
echo "deb [signed-by=/etc/apt/keyrings/callscribe.gpg] https://mistxs.github.io/callscribe/apt stable main" | sudo tee /etc/apt/sources.list.d/callscribe.list
sudo apt update
sudo apt install callscribe
```

Если ключ подписи ещё не добавлен в секреты GitHub Actions, репозиторий не подписан — используйте `[trusted=yes]`:

```bash
echo "deb [trusted=yes] https://mistxs.github.io/callscribe/apt stable main" | sudo tee /etc/apt/sources.list.d/callscribe.list
sudo apt update
sudo apt install callscribe
```

### Из готового `.deb`

Скачайте `callscribe_<версия>_<arch>.deb` из [Releases](https://github.com/Mistxs/callscribe/releases/latest) и установите (apt сам подтянет зависимости):

```bash
sudo apt install ./callscribe_1.2.0-1_amd64.deb
```

### Сборка из исходников

Нужны инструменты сборки (whisper.cpp собирается на месте; готовый бинарник gigastt скачивается с GitHub Releases):

```bash
sudo apt install build-essential cmake git curl ca-certificates python3 dpkg-dev dpkg
./linux/scripts/build-deb.sh
sudo apt install ./dist/linux/callscribe_*.deb
```

Пакет соберётся в `dist/linux/`. Повторная сборка использует кэш движков в `linux/.cache/`.

### Запуск

- Из меню приложений: **CallScribe** (окно с кнопками и иконка в трее), либо командой `callscribe`.
- CLI: `callscribe-cli` (те же команды `transcribe`, `record`, `mix`, `models`).

Приложение сразу показывает основное окно, а при закрытии сворачивается в трей (индикатор AppIndicator). На GNOME индикатор виден, если включено расширение AppIndicator (в Ubuntu оно стоит по умолчанию); на KDE/XFCE/Cinnamon работает из коробки. Если трея нет — окно просто остаётся открытым, запись всё равно работает.

### Что используется на Linux

- **Звук** — PipeWire-Pulse или PulseAudio: системный звук пишется с monitor-источника устройства вывода по умолчанию, микрофон — с источника по умолчанию. Дорожки сохраняются раздельно (`<имя>.m4a` и `<имя>.mic.m4a`) и расшифровываются отдельно, поэтому подписи «Вы» и «Собеседник» работают так же, как на macOS.
- **Экран (Wayland)** — через `xdg-desktop-portal` ScreenCast: при первом запуске записи система сама предложит выбрать монитор или окно. Видео пишется GStreamer (PipeWire → H.264), системный звук и микрофон — параллельно.
- **Экран (X11)** — используется `ximagesrc` (GStreamer), записывается весь экран; системный звук и микрофон — как в звонке.
- **GigaAM v3 (русский)** — готовый бинарник `gigastt` (ONNX Runtime), модель ~232 МБ скачивается при первом использовании в `~/.local/share/callscribe/Models/gigastt/`.
- **Whisper** — `whisper.cpp` (`whisper-cli`), GGML-модели скачиваются в `~/.local/share/callscribe/Models/whisper/`: `large-v3-turbo` (~574 МБ, по умолчанию), `large-v3` (~1.1 ГБ) или полная `large-v3-turbo-f16` (~1.6 ГБ).
- **Форматы и результаты** — те же `.txt` / `.srt` с той же структурой заголовка и очисткой текста, что и на macOS. Настройки лежат в `~/.config/callscribe/settings.json`, логи — в `~/.local/state/callscribe/CallScribe.log`.

Модели, записи и расшифровки не отправляются в сеть; после первой загрузки модели всё работает офлайн.

### Публикация APT-репозитория

Workflow `.github/workflows/build.yml` собирает `.deb` под `amd64` и `arm64`, прикладывает их к GitHub Release на теге `v*` и обновляет APT-репозиторий на ветке `gh-pages` (папка `apt/`) при пуше в `main`, на тегах и вручную через `workflow_dispatch`.

Чтобы репозиторий был доступен по `https://<владелец>.github.io/callscribe/apt`:

1. В настройках репозитория включите **Pages → Source: Deploy from a branch → `gh-pages` / `/ (root)`**. Ветку `gh-pages` создаст первый запуск workflow.
2. (Рекомендуется) Добавьте секрет **`APT_GPG_PRIVATE_KEY`**: сгенерируйте ключ без пароля (для CI), экспортируйте приватный ключ в base64 или как есть:
   ```bash
   gpg --batch --passphrase '' --quick-generate-key "CallScribe Archive Signing Key <you@example.com>" ed25519 sign 5y
   gpg --armor --export-secret-keys "CallScribe Archive Signing Key" | base64
   ```
   Содержимое команды вставьте в секрет `APT_GPG_PRIVATE_KEY` (Settings → Secrets and variables → Actions). Workflow подпишет `InRelease`/`Release.gpg` и положит публичный `key.gpg` в корень репозитория. Без секрета репозиторий собирается без подписи.

Проверить сборку и репозиторий локально можно без GitHub:

```bash
./linux/scripts/build-deb.sh
python3 linux/scripts/make-apt-repo.py dist/linux dist/apt
```

## Как пользоваться

1. Откройте CallScribe (на macOS — иконка в строке меню, на Linux — окно приложения или иконка в трее).
2. Выберите **«Записать звонок (аудио)»** или **«Записать экран (видео)»**. На Linux/Wayland система покажет окно выбора монитора или окна для записи экрана.
3. По окончании нажмите **«Остановить запись»**.
4. Дождитесь расшифровки. Готовый текст появится в папке расшифровок.

Уже записанный файл расшифровывается без записи в приложении: **«Расшифровать файл…»** в том же меню, дальше выберите аудио или видео в диалоге. Подходят `.m4a`, `.wav`, `.mp3`, `.mov`, `.mp4` и другие контейнеры, которые умеет открывать AVFoundation. Если рядом лежит парная дорожка `<имя>.mic.m4a`, она подхватится автоматически и в тексте появятся подписи «Вы» и «Собеседник».

По умолчанию всё лежит здесь:

```
~/Documents/CallScribe/
├── Recordings/     # .m4a (звонок) или .mov/.mp4 (экран), плюс .mic.m4a при записи микрофона
└── Transcripts/    # .txt и, если включено, .srt
```

На Linux видео сохраняется как `<дата>_screen.mp4`, аудио — `<дата>_call.m4a`, микрофон — `<дата>_*.mic.m4a`.

Папку можно поменять в настройках. Там же выбираются модель, язык, микрофон, авто-расшифровка и таймкоды.

## Почему две дорожки

При записи звонка создаются два файла:

- `2026-11-03_10-00-00_call.m4a` — **системный звук**, то есть голос собеседника и всё, что звучит в наушниках/колонках;
- `2026-11-03_10-00-00_call.mic.m4a` — **микрофон**, то есть ваш голос.

Они пишутся раздельно, потому что захватываются разными системными API. Так их можно точно выровнять по времени, не потерять качество и не получить эхо. Whisper внутри приложения смешивает обе дорожки автоматически — для расшифровки ничего делать не нужно.

## Отправить в другой сервис

Внешнему сервису обычно нужен один файл, поэтому в меню есть пункт **«Сделать один аудиофайл (.wav)»**: он смешивает системный звук и микрофон в `..._mixed.wav` (16 кГц, mono, PCM 16 бит — стандартный формат для распознавания речи) и показывает файл в Finder.

То же самое из терминала (на Linux бинарник называется `callscribe-cli` и доступен без пути):

```bash
callscribe-cli mix \
  ~/Documents/CallScribe/Recordings/2026-11-03_10-00-00_call.m4a \
  --mic ~/Documents/CallScribe/Recordings/2026-11-03_10-00-00_call.mic.m4a \
  --out ~/Desktop/call.wav
```

В окне Linux-приложения кнопка «Сделать один аудиофайл (.wav)» сохраняет файл рядом с записью как `<имя>.mixed.wav`.

Если запись видео (`.mov`), можно передать её как основной файл — аудиодорожка извлечётся автоматически.

### Модели

| Движок / модель | Размер | Когда выбирать |
|---|---:|---|
| GigaAM v3 (русский) | ~221 МБ | **Рекомендуется для русского**: естественные окончания, пунктуация, «ё», имена и термины |
| Whisper large-v3 | 626 МБ | Универсальный вариант, другие языки, автоопределение |
| Whisper large-v3 (полная) | 1.6 ГБ | Максимальное качество Whisper, если скорость и место не важны |
| Whisper large-v3 turbo | 632 МБ | Почти как large-v3, но быстрее |

Модель скачивается при первом использовании (или кнопкой «Скачать сейчас» в настройках) и хранится в:

```
macOS:  ~/Library/Application Support/CallScribe/Models/
Linux:  ~/.local/share/callscribe/Models/
├── GigaAM/v3_e2e_rnnt/ (macOS) или gigastt/ (Linux)   # ~221–232 МБ
└── ...                                                  # Whisper
```

На Linux для Whisper используются GGML-модели (см. раздел «Установка на Linux»): `large-v3-turbo` ~574 МБ по умолчанию, `large-v3` ~1.1 ГБ, `large-v3-turbo-f16` ~1.6 ГБ.

GigaAM — русскоязычная модель, для английского и автоопределения языка переключитесь на Whisper.

### Что влияет на качество

1. **GigaAM v3 для русского** — обычно точнее Whisper на именах, терминах, окончаниях и пунктуации. Это движок по умолчанию.
2. **Наушники** — если слушать звонок через динамики, микрофон записывает и собеседника. Приложение отбрасывает явное эхо, но лучше его не создавать.
3. **Раздельные дорожки** — системный звук и микрофон распознаются отдельно, поэтому голоса не накладываются и реплики не теряются.
4. **Имя в настройках** — подписывает ваши реплики в тексте (по умолчанию «Вы»).
5. **Whisper large-v3 (полная)** — если нужен универсальный движок и максимальное качество Whisper.

Можно пользоваться офлайн после первой загрузки.

GigaAM загружается почти мгновенно. Первая загрузка Whisper large-v3 в память занимает около 1–2 минут: Core ML компилирует модель под ваш чип. Приложение начинает готовить модель заранее, как только стартует запись, поэтому обычно к концу звонка она уже готова. В рамках одного запуска приложения повторные расшифровки идут быстро.

## CLI

В комплекте есть утилита для пакетной расшифровки. На macOS это `.build/release/callscribe-cli`, на Linux — `callscribe-cli` из `PATH` (примеры ниже работают с обоими, замените путь для macOS):

```bash
callscribe-cli transcribe запись.m4a --out ~/Desktop/расшифровка.txt
callscribe-cli transcribe видео.mp4 --language ru --timestamps --srt
callscribe-cli models
```

Опции: `--engine gigaam|whisper`, `--model`, `--language ru|auto`, `--mic`, `--offset`, `--my-name`, `--out`, `--timestamps`, `--srt`, `--quiet`.

Пример с двумя дорожками и GigaAM:

```bash
callscribe-cli transcribe \
  ~/Documents/CallScribe/Recordings/2026-11-03_10-00-59_call.m4a \
  --mic ~/Documents/CallScribe/Recordings/2026-11-03_10-00-59_call.mic.m4a \
  --engine gigaam --timestamps \
  --out ~/Documents/CallScribe/Transcripts/call-giga.txt
```

Запись без UI (диагностика):

```bash
callscribe-cli record --seconds 10
callscribe-cli record --video --seconds 5
callscribe-cli download-model --engine whisper --model large-v3-turbo
```

Во время записи можно прервать её по `Ctrl+C` — файл сохранится.

## Как это устроено

- **UI** — SwiftUI `MenuBarExtra`, без Dock-иконки (`LSUIElement`).
- **Захват** — `ScreenCaptureKit` для экрана и системного звука, `AVCaptureSession` для микрофона.
- **Файлы** — `AVAssetWriter`: `.mov` с H.264 + AAC для видео, `.m4a` для аудио. Дорожка микрофона пишется отдельно, чтобы потом аккуратно смешать её с системным звуком по меткам времени.
- **Расшифровка** — GigaAM v3 (ONNX Runtime) или WhisperKit (Core ML). Аудио декодируется в 16 кГц mono через `AVAssetReader`, каждая дорожка распознаётся **отдельно** (так голоса не накладываются и не теряются реплики), затем сегменты сводятся по времени с подписями спикеров. Для GigaAM используется нативный [gigastt-swift](https://github.com/ekhodzitsky/gigastt-swift).
- **Текст** — сегменты Whisper собираются в абзацы по паузам; опционально сохраняются таймкоды и SRT.
- **Linux** — Python 3 + GTK 3 (окно, трей через AppIndicator). Звук пишется `parec` (PipeWire-Pulse/PulseAudio) с monitor-источника и микрофона, видео — GStreamer (`pipewiresrc` через xdg-desktop-portal ScreenCast на Wayland, `ximagesrc` на X11). Расшифровка — готовый `gigastt` (GigaAM v3 ONNX) и собранный `whisper-cli` (whisper.cpp); оба бинарника и зависимости приходят внутри `.deb`. Обработка аудио (декодирование, обрезка тишины, смешивание в WAV) — через FFmpeg. Формат `.txt`/`.srt` и очистка текста портированы с macOS один в один.

## Ограничения

- Подписи «Вы» и «Собеседник» работают за счёт двух дорожек. Если в звонке несколько удалённых участников, все они попадут под «Собеседник» — диаризации внутри одной дорожки пока нет.
- Если слушать звонок через динамики, микрофон запишет и голос собеседника — будет эхо и дубли реплик. **Лучше использовать наушники.** Приложение отбрасывает явные эхо-куски микрофона, но при сильном эхе часть ваших коротких реплик может потеряться.
- GigaAM понимает только русский. Для других языков выберите Whisper.
- Для максимального качества Whisper можно выбрать полную модель large-v3 (1.6 ГБ) в настройках.
- Приложения с защищённым аудио (некоторые плееры/DRM) могут не отдавать звук через ScreenCaptureKit.
- Очень длинные записи (несколько часов) занимают много памяти при декодировании. Для часовых созвонов всё нормально.
- Нет нотаризации Apple Developer ID: приложение предназначено для локальной сборки и личного использования.
- Linux: на Wayland запись экрана идёт через системный диалог xdg-desktop-portal (нужен бэкенд портала для вашего окружения — GNOME/KDE/wlroots; в пакете он в Recommends). На X11 записывается весь экран целиком.
- Linux: на некоторых дистрибутивах без расширения AppIndicator (например, чистый GNOME) иконки в трее не будет — пользуйтесь окном приложения; запись и расшифровка работают одинаково.
- Linux: подписи спикеров зависят от раздельных дорожек; если в системе нет отдельного микрофона или микрофон отключён в настройках, будет одна дорожка системного звука.

## Разработка

```bash
swift build                 # debug (macOS)
swift build -c release      # release (macOS)
./scripts/build-app.sh      # собрать .app
```

Linux-часть:

```bash
PYTHONPATH=linux python3 -m unittest discover -s linux/tests -v   # тесты ядра
./linux/scripts/build-deb.sh                                      # собрать .deb
python3 linux/scripts/make-apt-repo.py dist/linux dist/apt        # собрать APT-репозиторий
```

Код Linux-версии лежит в `linux/callscribe_linux/`, упаковка и скрипты — в `linux/scripts/`, юнит-тесты — в `linux/tests/`.

Логи: macOS — `~/Library/Logs/CallScribe.log`, Linux — `~/.local/state/callscribe/CallScribe.log`.

## Приватность

Приложение не отправляет аудио, видео или текст на серверы. Единственный сетевой запрос — загрузка модели распознавания с Hugging Face / GitHub Releases (gigastt) при первом использовании. Дальше всё работает офлайн.

## Благодарности

- [GigaAM](https://github.com/salute-developers/GigaAM) — русская ASR-модель от SberDevices (MIT).
- [gigastt](https://github.com/ekhodzitsky/gigastt) / [gigastt-swift](https://github.com/ekhodzitsky/gigastt-swift) — ONNX Runtime-обвязка (MIT).
- [WhisperKit](https://github.com/argmaxinc/WhisperKit) и [Whisper](https://github.com/openai/whisper) — универсальный движок.

## Лицензия

MIT. См. [LICENSE](LICENSE).
