"""Мелкие помощники для inline-клавиатур (вынесены, чтобы экраны Minecraft не зависели от ui.py)."""


def B(text, data):
    return {"text": text, "callback_data": data}


def rows_of(buttons, per=2):
    return [buttons[i:i + per] for i in range(0, len(buttons), per)]
