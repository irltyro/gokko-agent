# gokko-agent

Живой статус [OpenCode](https://opencode.ai) в строке меню
[Gokko](https://github.com/Ryoku-dev/ryostore/tree/main/barstyles/gokko) для
[Ryoku](https://github.com/Ryoku-dev/ryoku).

Мод добавляет пункт **«Агент»** после **«Справка»** и показывает:

- работает OpenCode, свободен или недоступен;
- текущее действие одной строкой (например, `Ищет по коду`);
- файл или папку, с которой работает инструмент, — по клику открывается
  файловый менеджер.

Всё работает локально: ни промпты, ни текст сообщений, ни токены, ни пароли
никуда не отправляются.

> English version: [README.md](README.md)

## Возможности

- **Ноль нагрузки в простое** — пока меню закрыто, опроса нет.
- **Лёгкий** — один короткоживущий процесс на обновление, ~21 МБ пик,
  жёсткий лимит 200 МБ.
- **Переживает обновления Gokko** — systemd `.path` переприменяет патч сразу,
  таймер раз в 10 минут страхует.
- **Обратимый** — `uninstall` снимает патч и возвращает сохранённый оригинал.
- **Только локальный API** — без телеметрии.

## Требования

| Компонент | Версия |
|---|---|
| Ryoku с Gokko | проверено на Ryoku 1.1.0 и Gokko 0.3.6 |
| OpenCode | v2 с запущенным локальным сервисом (проверено на v2.4.3) |
| Python | 3.10+ |
| systemd user | опционально, для автопатча после обновлений Gokko |
| Nautilus | опционально, для «показать файл» |

Gokko должен быть уже установлен и активен. Установщик ищет его здесь:

```text
~/.local/share/ryoku/barstyles/gokko/upstream/MacBar.qml
~/.local/share/ryoku/barstyles/gokko/MacBar.qml
/usr/share/ryoku/barstyles/gokko/upstream/MacBar.qml
```

Активный view RyoStore определяется по
`~/.local/state/ryoku/store/barstyles.json`.

## Установка

```bash
git clone https://github.com/irltyro/gokko-agent.git
cd gokko-agent
install -Dm755 gokko-agent ~/.local/bin/gokko-agent
gokko-agent install
```

Или скачать только самодостаточный установщик:

```bash
mkdir -p ~/.local/bin
curl -fsSL https://raw.githubusercontent.com/irltyro/gokko-agent/main/gokko-agent \
  -o ~/.local/bin/gokko-agent
chmod +x ~/.local/bin/gokko-agent
gokko-agent install
```

`sudo` не нужен — всё ставится для текущего пользователя.

Затем откройте меню **«Агент»** в панели Gokko. Если панель не перезагрузилась:

```bash
ryoku reload
```

## Команды

```text
gokko-agent install        установить/обновить мод и автопатч
gokko-agent apply          применить патч сейчас (вызывает systemd)
gokko-agent status         показать состояние патча, helper и watcher
gokko-agent doctor         проверить якоря патча без записи
gokko-agent auto-install   поставить/включить только systemd-юниты
gokko-agent auto-remove    выключить/удалить systemd-юниты
gokko-agent uninstall      снять мод и восстановить QML
```

Флаги:

```text
--source PATH   патчить конкретный MacBar.qml
--store PATH    патчить конкретный view RyoStore
--no-store      не трогать view RyoStore
--no-reload     не вызывать `ryoku reload`
--no-auto       не ставить watcher (`install`)
--dry-run       показать изменения, ничего не записывая
--quiet         только ошибки
```

## Что меняет `install`

- helper → `~/.config/macbar/agent-status.py`;
- патч исходника Gokko и активного view RyoStore;
- нетронутый исходник → `~/.local/share/gokko-agent/pristine-MacBar.qml`;
- опционально systemd-юниты `gokko-agent.{path,timer,service}` в
  `~/.config/systemd/user/`;
- `ryoku reload` только если файл действительно изменился.

Патч идемпотентен: повторный `install`/`apply` пишет `изменений нет`.

## Как это работает

1. Helper читает URL и пароль из `~/.local/state/opencode/service.json`.
2. Обращается к локальному HTTP API OpenCode с basic auth:
   - `/api/session` — недавние сессии;
   - `/api/session/{id}/message?limit=2&order=desc&type=assistant` — только два
     последних ответа ассистента;
   - `/api/session/active` — признак активности.
3. Достаёт последний вызов инструмента и превращает имя и аргументы в короткое
   действие, печатает один JSON-объект.
4. Gokko запускает helper только при открытом меню **«Агент»**, раз в 2 секунды.
   Helper сразу завершается после вывода.
5. Если API ненадолго недоступен, последнее состояние переиспользуется 15
   секунд — меню не мигает «недоступен».

CLI-фолбэк (`opencode api …`) используется только при отказе HTTP.

## Приватность и безопасность

- **Только локально.** Helper подключается к URL, который публикует OpenCode,
  обычно `http://127.0.0.1:<port>`. Других хостов нет.
- **Без текста промптов.** Читаются только метаданные сессий, вызовы
  инструментов и два последних ответа ассистента. Текст разбирается ради имён
  инструментов и аргументов; он не печатается, не сохраняется и никуда не
  отправляется.
- **Без секретов в выводе.** Пароль OpenCode читается из `service.json` и
  используется для basic auth; он не печатается и не кэшируется.
- **Маленький кэш.** `~/.cache/macbar/agent-last.json` хранит только `state`,
  `status`, `action`, `session`, `file` и время.
- **Без телеметрии** и аналитики.
- **Обратимость.** Оригинал Gokko сохраняется до первого изменения.

## Потребление ресурсов

| Ситуация | Процессы | Память | CPU |
|---|---|---|---|
| Меню закрыто | 0 | 0 МБ | 0 |
| Меню открыто | 1 helper раз в 2 с | ~21 МБ пик RSS | ~50 мс на вызов |
| Жёсткий потолок | — | 200 МБ (`RLIMIT_AS` + systemd `MemoryMax`) | — |

Сам установщик запускается только при изменении Gokko (path-юнит) или раз в
10 минут (таймер) и занимает ~0.2 с.

## Удаление

```bash
gokko-agent uninstall
```

Команда выключает автопатч и восстанавливает оригинальный QML. Чтобы убрать
все следы:

```bash
rm -f ~/.local/bin/gokko-agent
rm -f ~/.config/macbar/agent-status.py
rm -rf ~/.local/share/gokko-agent
rm -f ~/.cache/macbar/agent-last.json
```

## Если что-то не работает

**Нет пункта «Агент»**

```bash
gokko-agent status
gokko-agent doctor
```

`doctor` проверяет якоря патча без записи. Если Gokko обновился и якоря
изменились, установщик сообщит `PatchError`; сохранённый оригинал останется
для `uninstall`.

**Статус «недоступен»**

Проверьте, что фоновый сервис OpenCode запущен и существует
`~/.local/state/opencode/service.json`. Запустите helper вручную:

```bash
python3 ~/.config/macbar/agent-status.py
```

Он должен вывести один JSON-объект. Если там `{"state": "offline", ...}`,
OpenCode не отвечает по опубликованному URL.

**Патч применился, а панель не изменилась**

```bash
ryoku reload
```

**«Показать файл» ничего не делает**

Сейчас используется `nautilus --select`. Установите Nautilus или поправьте
`revealAgentFile()` в пропатченном `MacBar.qml`.

## Разработка

```bash
make check   # тесты + проверка синтаксиса
make embed   # пересобрать встроенный helper в установщике
```

Правьте `agent-status.py`, затем `make embed` и коммитьте оба файла. Тест
проверяет, что helper внутри `gokko-agent` байт-в-байт совпадает с
`agent-status.py`.

Структура:

```text
gokko-agent       самодостаточный установщик/патчер (со встроенным helper)
agent-status.py   исходник helper, ставится в ~/.config/macbar/
tools/            сборка встроенного helper
tests/            тесты
```

## Благодарности

- [Gokko](https://github.com/Ryoku-dev/ryostore/tree/main/barstyles/gokko) —
  macOS-подобный Liquid Glass barstyle для
  [Ryoku](https://github.com/Ryoku-dev/ryoku), автор **aethctl** и участники
  Ryoku.
- [MacShell](https://github.com/0-ss/MacShell) — исходный проект, от которого
  адаптирован Gokko, автор **Rickky (0-ss)** и участники.
- Мод независим и не связан с мейнтейнерами Ryoku/Gokko. Исходники Gokko здесь
  **не распространяются**: установщик патчит уже установленную копию.

## Лицензия

MIT — см. [LICENSE](LICENSE). Gokko и MacShell сохраняют свои лицензии и
копирайты.
