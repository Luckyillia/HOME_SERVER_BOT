"""Нажимает ВСЕ кнопки бота по цепочке (как пользователь) и проверяет, что ни одна не падает.

Начинаем с «Главной»; каждое нажатие порождает новые кнопки, их тоже нажимаем, пока не обойдём всё.
Мир подставной (см. conftest.py): Docker, Telegram, реестры, Immich, Pi-hole и Minecraft.
"""

from html.parser import HTMLParser

ALLOWED_TAGS = {"b", "i", "u", "s", "a", "code", "pre", "tg-spoiler"}


class _Checker(HTMLParser):
    """Telegram принимает только несколько тегов; кривой HTML он отвергает, и пользователь видит «сырой» текст."""

    def __init__(self):
        super().__init__()
        self.stack, self.errors = [], []

    def handle_starttag(self, tag, attrs):
        if tag not in ALLOWED_TAGS:
            self.errors.append(f"тег <{tag}> не поддерживается")
        self.stack.append(tag)

    def handle_endtag(self, tag):
        if not self.stack or self.stack.pop() != tag:
            self.errors.append(f"лишний или неправильно вложенный </{tag}>")


def html_errors(text):
    c = _Checker()
    c.feed(text)
    c.close()
    return c.errors + ([f"не закрыт <{c.stack[-1]}>"] if c.stack else [])


BAD = ("❌ Ошибка", "🤷", "Неизвестная команда", "Неизвестный экран", "Traceback")
ANSWERED = ("sendMessage", "editMessageText", "sendPhoto", "sendDocument", "follow_logs")


def press(world, data):
    from homebot import panel, ui
    world.sent.clear()
    ui.PENDING.clear()
    ui.handle_callback({"id": "cb", "data": data, "message": {"message_id": panel.STATE["id"] or 1}})


def test_every_inline_button_works(world):
    from homebot import minecraft, ui
    from conftest import make_snaps
    minecraft.ensure_monitor("atm10")           # чтобы на экране мониторов были и кнопки Minecraft-монитора
    day = 86400                                 # много копий разного возраста: появятся все кнопки очистки
    world.base_snaps = make_snaps((3600, 3 * 3600, 26 * 3600, 3 * day, 10 * day, 20 * day, 40 * day, 60 * day))
    world.reset_state()
    ui.show("home")
    queue, seen, problems = list(dict.fromkeys(world.callbacks())), set(), []
    while queue:
        data = queue.pop(0)
        if data in seen:
            continue
        seen.add(data)
        world.reset_state()
        press(world, data)
        for t in world.texts():
            if any(b in t for b in BAD):
                problems.append((data, t[:160]))
            for e in html_errors(t):
                problems.append((data, f"HTML для Telegram: {e}: {t[:100]!r}"))
            if len(t) > 4096:
                problems.append((data, f"сообщение {len(t)} знаков, лимит Telegram 4096"))
        if not any(s["method"] in ANSWERED for s in world.sent) and data != "x:fs":
            problems.append((data, "нет ответа"))
        for cb in world.callbacks():
            if len(cb.encode()) > 64:
                problems.append((cb, "callback_data длиннее 64 байт"))
            if cb not in seen:
                queue.append(cb)
    screens = {d.split(":")[1] for d in seen if d.startswith("s:")}
    unreached = set(ui.SCREENS) - screens
    print(f"\nнажато кнопок: {len(seen)}, открыто экранов: {len(screens)}")
    assert not problems, "\n".join(f"{d}: {t}" for d, t in problems)
    assert not unreached, f"экраны, до которых нельзя дойти кнопками: {sorted(unreached)}"
    assert len(seen) > 100


def test_keyboard_buttons_open_existing_screens(world):
    from homebot import ui
    for label, key in ui.BUTTONS.items():
        assert key in ui.SCREENS, f"кнопка «{label}» ведёт на несуществующий экран {key}"
    from homebot.util import norm
    for row in ui.MAIN_KB["keyboard"]:
        for label in row:
            assert norm(label) in ui.BUTTONS, f"кнопка клавиатуры «{label}» ни к чему не привязана"


def test_every_keyboard_button_and_command_responds(world):
    from homebot import ui
    msg_id = 10
    for label in ui.BUTTONS:
        world.sent.clear()
        msg_id += 1
        ui.handle_message({"message_id": msg_id, "chat": {"id": 42}, "text": label})
        assert any(s["method"] in ANSWERED for s in world.sent), f"«{label}» не ответила"
        assert not any(b in t for t in world.texts() for b in BAD), f"«{label}»: {world.texts()}"
    for cmd, _ in ui.COMMANDS:
        world.sent.clear()
        msg_id += 1
        ui.handle_message({"message_id": msg_id, "chat": {"id": 42}, "text": f"/{cmd}"})
        assert any(s["method"] in ANSWERED for s in world.sent), f"/{cmd} не ответила"
        assert not any(b in t for t in world.texts() for b in BAD), f"/{cmd}: {world.texts()}"


def test_foreign_chat_is_ignored(world):
    """Бот отвечает только владельцу: чужие сообщения и нажатия кнопок игнорируются."""
    from homebot import app
    app.handle_update({"update_id": 1, "message": {"message_id": 1, "chat": {"id": 999}, "text": "/status"}})
    app.handle_update({"update_id": 2, "callback_query": {
        "id": "x", "data": "x:y:stop:atm10", "message": {"message_id": 1, "chat": {"id": 999}}}})
    assert not world.sent and not [c for c in world.cmds if c[:2] == ["docker", "stop"]]
    app.handle_update({"update_id": 3, "message": {"message_id": 2, "chat": {"id": 42}, "text": "/status"}})
    assert any(s["method"] == "sendMessage" for s in world.sent)
