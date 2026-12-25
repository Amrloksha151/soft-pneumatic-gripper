# Needs lcd_api.py and machine_i2c_lcd.py from github.com/dhylands/python_lcd
from machine import Pin, SoftI2C
from time import sleep
from machine_i2c_lcd import I2cLcd

ROWS, COLS = 2, 16

# 5x8 pictures, one number per pixel row
EMOJIS = {
    "heart": (0, 10, 31, 31, 14, 4, 0, 0),
    "smile": (0, 10, 10, 0, 17, 14, 0, 0),
    "sad":   (0, 10, 10, 0, 14, 17, 0, 0),
    "wink":  (0, 2, 26, 0, 17, 14, 0, 0),
    "star":  (0, 4, 31, 14, 10, 17, 0, 0),
    "check": (0, 1, 3, 22, 28, 8, 0, 0),
    "cross": (0, 17, 10, 4, 10, 17, 0, 0),
    "bell":  (4, 14, 14, 14, 31, 0, 4, 0),
    "music": (2, 3, 2, 2, 14, 30, 12, 0),
    "fire":  (4, 6, 14, 15, 27, 27, 14, 0),
}

# real emoji characters map to the same pictures
ALIASES = {
    "\u2764": "heart", "\U0001F642": "smile", "\U0001F60A": "smile",
    "\U0001F641": "sad", "\U0001F622": "sad", "\U0001F609": "wink",
    "\u2B50": "star", "\u2705": "check", "\u274C": "cross",
    "\U0001F514": "bell", "\U0001F3B5": "music", "\U0001F525": "fire",
}


def tokenize(text):
    """Split text into single characters and emoji names."""
    tokens, i = [], 0
    while i < len(text):
        ch = text[i]
        if ch == ":":
            end = text.find(":", i + 1)
            if end > 0 and text[i + 1:end] in EMOJIS:
                tokens.append(text[i + 1:end])
                i = end + 1
                continue
        if ch in ALIASES:
            tokens.append(ALIASES[ch])
        elif ch != "\ufe0f":                  # invisible emoji modifier
            tokens.append(ch if " " <= ch <= "}" else "?")
        i += 1
    return tokens


def wrap(tokens):
    """Break tokens into screen lines, keeping words whole if possible."""
    lines = []
    while tokens:
        if len(tokens) <= COLS:
            lines.append(tokens)
            break
        cut = COLS
        while cut > 0 and tokens[cut] != " ":
            cut -= 1
        if cut == 0:
            cut = COLS                        # very long word, split it
        lines.append(tokens[:cut])
        tokens = tokens[cut:]
        while tokens and tokens[0] == " ":
            tokens = tokens[1:]
    return lines


class EmojiLcd:
    def __init__(self, sda, scl):
        i2c = SoftI2C(sda=Pin(sda), scl=Pin(scl), freq=100000)
        found = [a for a in i2c.scan() if 0x20 <= a <= 0x27 or 0x38 <= a <= 0x3F]
        if not found:
            raise OSError("LCD not found, check wiring and power")
        self.lcd = I2cLcd(i2c, found[0], ROWS, COLS)

    def show(self, text, page_time=2):
        lines = wrap(tokenize(text))
        for start in range(0, max(len(lines), 1), ROWS):
            if start:
                sleep(page_time)
            self._draw(lines[start:start + ROWS])

    def _draw(self, lines):
        self.lcd.clear()
        slots = {}                            # emoji name -> slot 0..7
        for row, line in enumerate(lines):
            for col, token in enumerate(line):
                if token in EMOJIS:
                    if token not in slots and len(slots) < 8:
                        slots[token] = len(slots)
                        self.lcd.custom_char(slots[token], bytearray(EMOJIS[token]))
                    char = chr(slots[token]) if token in slots else "?"
                else:
                    char = token
                self.lcd.move_to(col, row)
                self.lcd.putchar(char)
