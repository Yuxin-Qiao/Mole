"""Small VT screen and terminal peer for the Mole interactive PTY fixture."""

import codecs
from collections import Counter
from dataclasses import dataclass, replace
import re
import unicodedata


ESC = b"\x1b"
CSI = ESC + b"["
ST = ESC + b"\\"
CSI_TOKEN = re.compile(rb"\x1b\[([0-?]*)([ -/]*)([@-~])")
STRING_TOKEN = re.compile(rb"\x1b([\]P_^X])([^\x1b\x07]*)(?:\x1b\\|\x07)")
TEXT = re.compile(rb"[^\x00-\x1f\x7f]+")
XTERM = tuple(bytes.fromhex(value) for value in (
    "000000 cd0000 00cd00 cdcd00 0000ee cd00cd 00cdcd e5e5e5 "
    "7f7f7f ff0000 00ff00 ffff00 5c5cff ff00ff 00ffff ffffff"
).split())
THEMES = {"dark": ("e6e6e6", "121212"), "light": ("1c1c1c", "f5f5f5")}


def indexed_rgb(index):
    if index < 16:
        return XTERM[index]
    if index >= 232:
        return bytes([8 + 10 * (index - 232)] * 3)
    ramp = (0, 95, 135, 175, 215, 255)
    index -= 16
    return bytes((ramp[index // 36], ramp[(index // 6) % 6], ramp[index % 6]))


def luminance(rgb):
    def linear(byte):
        value = byte / 255
        return value / 12.92 if value <= 0.04045 else ((value + 0.055) / 1.055) ** 2.4

    return sum(weight * linear(byte) for weight, byte in zip((0.2126, 0.7152, 0.0722), rgb))


@dataclass(frozen=True)
class Style:
    fg: bytes | int | None = None
    bg: bytes | int | None = None
    attrs: frozenset = frozenset()

    def measurement(self, defaults):
        def resolve(value, default, bright=False):
            if isinstance(value, int):
                return indexed_rgb(value + 8 if bright and value < 8 else value)
            return value if value is not None else default

        fg = resolve(self.fg, defaults[10], "bold" in self.attrs)
        bg = resolve(self.bg, defaults[11])
        if "reverse" in self.attrs:
            fg, bg = bg, fg
        if "faint" in self.attrs:
            # Approximation for this fixture's terminal, since faint is renderer-specific.
            fg = bytes((front + back) // 2 for front, back in zip(fg, bg))
        low, high = sorted((luminance(fg), luminance(bg)))
        ratio = (high + 0.05) / (low + 0.05)

        def encoding(value):
            if isinstance(value, bytes):
                return "#" + value.hex()
            if isinstance(value, int):
                return f"ansi:{value}"
            return "default"

        return {
            "fg": encoding(self.fg), "bg": encoding(self.bg), "attributes": sorted(self.attrs),
            "effective_fg": "#" + fg.hex(), "effective_bg": "#" + bg.hex(),
            "contrast": round(ratio, 2), "contrast_at_least_4_5": ratio >= 4.5,
        }


DEFAULT = Style()
ATTR_ON = {1: "bold", 2: "faint", 3: "italic", 4: "underline", 5: "blink",
           7: "reverse", 8: "hidden", 9: "strike"}
ATTR_OFF = {22: ("bold", "faint"), 23: ("italic",), 24: ("underline",), 25: ("blink",),
            27: ("reverse",), 28: ("hidden",), 29: ("strike",)}


class Terminal:
    def __init__(self, columns, rows, theme):
        self.columns, self.rows = columns, rows
        self.style = DEFAULT
        self.primary = [self.blank() for _ in range(rows)]
        self.cells = self.primary
        self.x = self.y = 0
        self.top, self.bottom = 0, rows - 1
        self.alt = False
        self.cursor_visible = True
        self.autowrap = True
        self.modes = {7, 25}
        self.saved = self.primary_cursor = (0, 0, DEFAULT)
        self.previous = " "
        foreground, background = (bytes.fromhex(color) for color in THEMES[theme])
        self.initial_colors = {10: foreground, 11: background, 12: foreground}
        self.colors = self.initial_colors.copy()
        self.pending = b""
        self.decoder = codecs.getincrementaldecoder("utf-8")()
        self.replies = []
        self.router_states = []
        self.screen_sequences = []
        self.stats = Counter()
        self.unsupported = set()

    def blank(self, count=None):
        return [(" ", self.style)] * (self.columns if count is None else count)

    @property
    def lines(self):
        # A wide character's continuation occupies a cell but has no text.
        return ["".join(char for char, _ in row).rstrip() for row in self.cells]

    def style_at(self, row, token):
        start = self.lines[row].index(token)
        text_offset = 0
        found = set()
        for char, style in self.cells[row]:
            if start <= text_offset < start + len(token) and char.strip():
                found.add(style)
            text_offset += len(char)
        return sorted((style.measurement(self.colors) for style in found), key=str)

    def reply(self, request, response):
        self.replies.append({"request": request, "response": response.decode("ascii")})
        return response

    def move(self, x, y):
        self.x = max(0, min(x, self.columns - 1))
        self.y = max(0, min(y, self.rows - 1))

    def scroll(self, first, last, count):
        span = self.cells[first:last + 1]
        amount = min(abs(count), len(span))
        blanks = [self.blank() for _ in range(amount)]
        self.cells[first:last + 1] = span[amount:] + blanks if count > 0 else blanks + span[:len(span)-amount]

    def linefeed(self):
        if self.y == self.bottom:
            self.scroll(self.top, self.bottom, 1)
        else:
            self.y = min(self.y + 1, self.rows - 1)

    def put(self, char):
        if unicodedata.combining(char) or char in "\ufe0e\ufe0f":
            x = max(0, self.x - 1)
            if not self.cells[self.y][x][0] and x:
                x -= 1
            preceding, style = self.cells[self.y][x]
            self.cells[self.y][x] = (preceding + char, style)
            return
        width = 2 if unicodedata.east_asian_width(char) in ("W", "F") else 1
        if self.x + width > self.columns and self.autowrap:
            self.x = 0
            self.linefeed()
        x = min(self.x, self.columns - width)
        row = self.cells[self.y]
        if x and not row[x][0]:
            row[x - 1] = (" ", self.style)
        if x + width < self.columns and not row[x + width][0]:
            row[x + width] = (" ", self.style)
        row[x:x + width] = [(char, self.style)] + [("", self.style)] * (width - 1)
        self.previous = char
        self.x = x + width

    def sgr(self, params):
        fields = iter(params.split(";"))
        for field in fields:
            code, *subparams = field.split(":")
            code = int(code or 0)
            if code == 0:
                self.style = DEFAULT
            elif code in ATTR_ON:
                self.style = replace(self.style, attrs=self.style.attrs | {ATTR_ON[code]})
            elif code in ATTR_OFF:
                self.style = replace(self.style, attrs=self.style.attrs.difference(ATTR_OFF[code]))
            elif code in (38, 48, 58):
                args = iter(subparams) if subparams else fields
                mode = next(args)
                if mode == "2":
                    channels = subparams[-3:] if subparams else [next(args) for _ in range(3)]
                    color = bytes(map(int, channels))
                    self.stats["rgb_sgr"] += 1
                elif mode == "5":
                    color = int(next(args))
                    self.stats["indexed_sgr"] += 1
                else:
                    raise ValueError(f"unsupported SGR color mode {mode!r}")
                if code != 58:  # xterm underline color doesn't affect text contrast.
                    self.style = replace(self.style, **{"fg" if code == 38 else "bg": color})
            elif 30 <= code <= 37 or 90 <= code <= 97:
                self.style = replace(self.style, fg=code - 30 if code < 90 else code - 82)
                self.stats["ansi_sgr"] += 1
            elif 40 <= code <= 47 or 100 <= code <= 107:
                self.style = replace(self.style, bg=code - 40 if code < 100 else code - 92)
                self.stats["ansi_sgr"] += 1
            elif code in (39, 49):
                self.style = replace(self.style, **{"fg" if code == 39 else "bg": None})
            elif code != 59:
                self.unsupported.add(f"SGR {field}")

    def mode(self, mode, enable):
        if enable:
            self.modes.add(mode)
        else:
            self.modes.discard(mode)
        if mode in (25, 47, 1047, 1049, 2004):
            self.screen_sequences.append(f"\x1b[?{mode}{'h' if enable else 'l'}")
        if mode in (47, 1047, 1049):
            if enable and not self.alt:
                self.primary_cursor = self.x, self.y, self.style
                self.cells = [self.blank() for _ in range(self.rows)]
                self.move(0, 0)
            elif not enable and self.alt:
                self.cells = self.primary
                self.x, self.y, self.style = self.primary_cursor
            self.alt = enable
            self.stats["alt_enter" if enable else "alt_leave"] += 1
            self.stats[f"alt_{mode}"] += 1
        elif mode == 25:
            self.cursor_visible = enable
            self.stats["cursor_show" if enable else "cursor_hide"] += 1
        elif mode == 7:
            self.autowrap = enable
        elif mode == 2026:
            self.stats["synchronized_frames_started" if enable else "synchronized_frames_ended"] += 1

    def csi(self, params, intermediate, final):
        x, y = min(self.x, self.columns - 1), self.y
        if final == "m" and not params.startswith(">"):
            self.sgr(params)
        elif params.startswith("?") and final in ("h", "l"):
            for mode in params[1:].split(";"):
                self.mode(int(mode), final == "h")
        elif intermediate == "$" and final == "p" and params.startswith("?"):
            mode = int(params[1:])
            state = (1 if mode in self.modes else 2) if mode in (7, 25, 1049, 2004, 2026) else 0
            return self.reply(f"DECRQM {mode}", CSI + f"?{mode};{state}$y".encode())
        elif final == "n" and params in ("5", "6", "?6"):
            response = b"0n" if params == "5" else f"{'?' if params == '?6' else ''}{y+1};{x+1}R".encode()
            return self.reply(f"DSR {params}", CSI + response)
        elif final == "c" and params in ("", "0", ">", ">0"):
            response = b">41;390;0c" if params.startswith(">") else b"?62;4;6;22c"
            return self.reply("DA2" if params.startswith(">") else "DA1", CSI + response)
        elif final == "u" and params == "?":
            return self.reply("kitty keyboard", CSI + b"?0u")
        elif final == "W" and params == "?5":
            pass  # DECST8C restores the default eight-column tab stops modeled here.
        elif final == "t" and params in ("14", "16", "18"):
            response = {"14": f"4;{self.rows*16};{self.columns*8}t", "16": "6;16;8t",
                        "18": f"8;{self.rows};{self.columns}t"}[params]
            return self.reply(f"XTWINOPS {params}", CSI + response.encode())
        elif (final == "u" and params.startswith((">", "<", "="))) or (final == "m" and params.startswith(">")) or (final == "q" and intermediate == " "):
            pass  # Keyboard negotiation and cursor shape don't alter screen cells.
        elif not intermediate and re.fullmatch(r"[\d;]*", params):
            self.screen_csi(params, final, x, y)
        else:
            self.unsupported.add(f"CSI {params}{intermediate}{final}")
        return b""

    def screen_csi(self, params, final, x, y):
        args = [int(part or 0) for part in params.split(";")]
        value = args[0]
        n = value or 1
        movements = {"A": (x, y-n), "B": (x, y+n), "e": (x, y+n), "C": (x+n, y),
                     "a": (x+n, y), "D": (x-n, y), "E": (0, y+n), "F": (0, y-n),
                     "G": (n-1, y), "`": (n-1, y), "d": (x, n-1)}
        if final in movements:
            self.move(*movements[final])
        elif final in "Hf":
            col = (args[1] or 1) if len(args) > 1 else 1
            self.move(col-1, n-1)
        elif final in "JKX":
            if final == "J":
                rows = {0: range(y+1, self.rows), 1: range(y), 2: range(self.rows), 3: range(0)}
                for row in rows[value]:
                    self.cells[row] = self.blank()
                if value not in (0, 1):
                    return
            start, end = {0: (x, self.columns), 1: (0, x+1), 2: (0, self.columns)}.get(value, (0, 0))
            if final == "X":
                start, end = x, min(x+n, self.columns)
            self.cells[y][start:end] = self.blank(end-start)
        elif final in "@P":
            count = min(n, self.columns-x)
            tail = self.cells[y][x:]
            self.cells[y][x:] = self.blank(count) + tail[:len(tail)-count] if final == "@" else tail[count:] + self.blank(count)
        elif final in "LMST":
            first = y if final in "LM" else self.top
            self.scroll(first, self.bottom, n if final in "MS" else -n)
        elif final == "r":
            self.top = n-1
            self.bottom = (args[1] or self.rows)-1 if len(args) > 1 else self.rows-1
            self.move(0, 0)
        elif final == "b":
            for _ in range(n):
                self.put(self.previous)
        elif final == "s":
            self.saved = self.x, self.y, self.style
        elif final == "u":
            self.x, self.y, self.style = self.saved
        else:
            self.unsupported.add(f"CSI {params}{final}")

    def string(self, kind, payload):
        if kind == b"P" and payload.startswith(b"+q"):
            responses = []
            capabilities = {"RGB": b"8/8/8", "Tc": b"", "Co": b"256"}
            for encoded in payload[2:].split(b";"):
                cap = bytes.fromhex(encoded.decode()).decode("ascii")
                value = capabilities.get(cap)
                body = b"0+r" + encoded if value is None else b"1+r" + encoded
                if value:
                    body += b"=" + value.hex().encode()
                responses.append(self.reply(f"XTGETTCAP {cap}", ESC + b"P" + body + ST))
            return b"".join(responses)
        if kind != b"]":
            self.unsupported.add(f"ESC {kind.decode()} string")
            return b""
        code, _, value = payload.partition(b";")
        if code.isdigit() and int(code) in self.colors:
            index = int(code)
            if value == b"?":
                rgb = b"/".join(f"{component*257:04x}".encode() for component in self.colors[index])
                return self.reply(f"OSC {index}", ESC + b"]" + code + b";rgb:" + rgb + ST)
            if value.startswith(b"#") and len(value) == 7:
                self.colors[index] = bytes.fromhex(value[1:].decode())
            elif value.startswith(b"rgb:"):
                self.colors[index] = bytes(round(255 * int(part, 16) / (16**len(part)-1)) for part in value[4:].split(b"/"))
            else:
                self.unsupported.add(f"OSC {index} color syntax")
        elif code in (b"110", b"111", b"112"):
            index = int(code) - 100
            self.colors[index] = self.initial_colors[index]
        elif code == b"7501":
            self.router_states.append(value.decode("ascii"))
        elif code not in (b"0", b"1", b"2", b"8"):
            self.unsupported.add(f"OSC {code.decode(errors='replace')}")
        return b""

    def feed(self, data):
        self.pending += data
        position = 0
        responses = []
        while position < len(self.pending):
            control = self.pending[position:position+1]
            if control == ESC:
                prefix = self.pending[position+1:position+2]
                if not prefix:
                    break
                if prefix in (b"[", b"]", b"P", b"_", b"^", b"X"):
                    pattern = CSI_TOKEN if prefix == b"[" else STRING_TOKEN
                    match = pattern.match(self.pending, position)
                    if not match:
                        break
                    if prefix == b"[":
                        responses.append(self.csi(*(part.decode("ascii") for part in match.groups())))
                    else:
                        responses.append(self.string(*match.groups()))
                    position = match.end()
                    continue
                if prefix in (b"(", b")"):
                    if position + 2 == len(self.pending):
                        break
                    position += 1  # ASCII character-set designation from terminfo.
                elif prefix == b"M":
                    if self.y == self.top:
                        self.scroll(self.top, self.bottom, -1)
                    else:
                        self.move(self.x, self.y-1)
                elif prefix in (b"D", b"E"):
                    self.linefeed()
                    if prefix == b"E":
                        self.x = 0
                elif prefix == b"7":
                    self.saved = self.x, self.y, self.style
                elif prefix == b"8":
                    self.x, self.y, self.style = self.saved
                elif prefix not in (b"=", b">"):
                    self.unsupported.add(f"ESC {prefix!r}")
                position += 2
                continue
            match = TEXT.match(self.pending, position)
            if match:
                for char in self.decoder.decode(match[0]):
                    self.put(char)
                position = match.end()
                continue
            if control == b"\r":
                self.x = 0
            elif control in (b"\n", b"\v", b"\f"):
                self.linefeed()
            elif control == b"\b":
                self.move(self.x-1, self.y)
            elif control == b"\t":
                self.move((self.x//8+1)*8, self.y)
            elif control not in (b"\0", b"\x07", b"\x0e", b"\x0f", b"\x7f"):
                self.unsupported.add(f"control {control.hex()}")
            position += 1
        self.pending = self.pending[position:]
        if len(self.pending) > 4096:
            raise ValueError(f"unfinished terminal sequence {self.pending[:100]!r}")
        return b"".join(responses)
